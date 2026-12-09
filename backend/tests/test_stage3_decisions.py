"""从锁定材料、流式调用、出处核验到历史发布。并发测试显式跨越事务边界。"""

import json
import time
import wave
from datetime import timedelta
from io import BytesIO
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from app.db.base import utcnow
from app.models import IdempotencyRecord, LLMCallLog
from app.models.projects import SpeechJob
from app.services import answer_speech, llm_client
from app.services import decision_model as model
from conftest import API, BASE, METADATA, cloud, data, err, uid
from pydantic import SecretStr
from sqlalchemy import select


def question(**parts):
    return {"request_id": uid(), "question_text": "工作温度的证据是否一致？", **parts}


def test_published_evidence_is_immutable_and_replayable(client, decision_topic):
    url = decision_topic + "/decisions"
    body = question()
    answer = data(client.post(url, json=body))
    result = answer["result_json"]
    assert answer["judgment_status"] == "insufficient_evidence"
    assert result["missing_info_gaps"] and result["next_actions"] and result["speech_script"]
    (conflict,) = result["conflicts"]
    assert {r["material_id"] for r in conflict["side_a_refs"] + conflict["side_b_refs"]} == {
        m["material_id"] for m in answer["material_snapshot_json"][:2]
    }
    for item in answer["material_snapshot_json"]:
        revision = data(client.get(f"{API}/materials/{item['material_id']}/revisions/{item['version']}"))
        for fact in result["core_facts"]:
            for r in fact["source_refs"]:
                if r["material_revision_id"] == revision["id"]:
                    assert revision["normalized_text"][r["char_start"] : r["char_end"]] == r["quote"]
    assert data(client.get(decision_topic))["latest_analysis_at"] == answer["created_at"]
    data(client.delete(f"{API}/materials/{answer['material_snapshot_json'][0]['material_id']}"))
    assert data(client.get(url)) == [answer] == [data(client.get(f"{API}/decisions/{answer['id']}"))]
    assert data(client.post(url, json=body)) == answer
    progress = data(client.get(url + "/requests/" + body["request_id"]))
    assert progress["stage"] == "succeeded" and progress["answer_id"] == answer["id"]
    err(client.post(url, json=question()), 422, 42211)
    err(client.post(url, json={**body, "question_text": "同号不同题"}), 409, 40906)


def test_grounding_retracts_invalid_offsets_wrong_document_and_one_sided_conflicts(
    client, decision_topic, monkeypatch, config
):
    def respond(payload, _):
        raw = model.mock(payload["question"], payload["materials"])
        r = raw["result_json"]
        f = r["core_facts"][0]
        ref = f["source_refs"][0]
        # 未传坐标但引文唯一，可以精确回填；显式越界、错属或伪造版本不能修复。
        f["source_refs"] = [{k: v for k, v in ref.items() if k not in ("char_start", "char_end")}]
        r["core_facts"].append(
            dict(
                label="fact",
                text="伪造的审定结果",
                source_refs=[
                    {**ref, "material_id": 999},
                    {**ref, "quote": "改写后的引文", "char_end": 100000},
                    {**ref, "material_revision_id": 999},
                    {**ref, "quote": "编造出处"},
                ],
            )
        )
        conflict = r["conflicts"][0]
        r["conflicts"] += [{**conflict, "side_b_refs": [ref]}, {**conflict, "side_b_refs": []}]
        r["judgment"]["summary"] = r["speech_script"] = "伪造的审定结果"
        raw["judgment_status"] = "sufficient"
        return raw

    calls = cloud(monkeypatch, config, respond)
    answer = data(client.post(decision_topic + "/decisions", json=question()))
    r = answer["result_json"]
    assert len(calls) == 1 and answer["judgment_status"] == "insufficient_evidence"
    assert len(r["conflicts"]) == 1 and len(r["unverified_warnings"]) >= 6
    assert "伪造" not in str(r["core_facts"]) + r["speech_script"]
    assert r["core_facts"][0]["source_refs"][0]["char_start"] == 8
    assert r["next_actions"] == []


def test_length_guard_and_no_relevant_facts(client, config, decision_topic):
    url = decision_topic + "/decisions"
    a = data(client.post(url, json=question(question_text="鱼类品种？")))
    assert a["judgment_status"] == "insufficient_evidence" and not a["result_json"]["core_facts"]
    config.t3_max_context_chars = 15
    err(client.post(url, json=question()), 413, 41300)
    with client.app.state.db.read() as s:
        assert len(s.scalars(select(LLMCallLog)).all()) == 1


@pytest.mark.parametrize(
    "failure", ["invalid_json", "wrong_structure", "rate_limit", "fenced_defaults", "success"]
)
def test_streaming_single_call_and_usage(client, config, decision_topic, monkeypatch, failure):
    cfg = config
    cfg.llm_mode, cfg.llm_api_key, cfg.llm_decision_model = "openai", SecretStr("isolated"), "decision-test"
    calls = []

    class Stream(list):
        def close(self):
            pass

    def complete(**options):
        calls.append(options)
        if failure == "rate_limit":
            exc = RuntimeError()
            exc.status_code = 429
            raise exc
        payload = json.loads(options["messages"][1]["content"])
        raw = model.mock(payload["question"], payload["materials"])
        if failure == "wrong_structure":
            raw["result_json"]["conflicts"] = {}
        content = "<bad JSON>" if failure == "invalid_json" else json.dumps(raw)
        if failure == "fenced_defaults":
            result = raw["result_json"]
            for key in ("speech_script", "unverified_warnings"):
                del result[key]
            for item in [*result["core_facts"], result["judgment"], *result["next_actions"]]:
                del item["label"]
            content = "`" * 3 + "json\n" + json.dumps(raw) + "\n" + "`" * 3
        usage = SimpleNamespace(
            prompt_tokens=100, completion_tokens=21, prompt_tokens_details=SimpleNamespace(cached_tokens=8)
        )
        chunks = [
            SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content=t), finish_reason=finish)], usage=None
            )
            for t, finish in [(content[:5], None), (content[5:], "stop")]
        ]
        return Stream(chunks + [SimpleNamespace(choices=[], usage=usage)])

    stub = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=complete)), close=lambda: None
    )
    monkeypatch.setattr(llm_client, "build_client", lambda _: stub)
    url = decision_topic + "/decisions"
    body = question()
    for _ in range(2):
        res = client.post(url, json=body)
        if failure in ("success", "fenced_defaults"):
            assert data(res)["model_name"] == "decision-test"
        else:
            code = 42901 if failure == "rate_limit" else 50201
            err(res, code // 100, code)
            progress = data(client.get(url + "/requests/" + body["request_id"]))
            assert (
                progress["stage"] == "failed" and progress["error_code"] == code and not progress["answer_id"]
            )
    assert len(calls) == 1 and calls[0]["stream"] and calls[0]["extra_body"]["enable_thinking"]
    with client.app.state.db.read() as s:
        log = s.scalars(select(LLMCallLog)).one()
        assert (
            log.status == ("success" if failure in ("success", "fenced_defaults") else "failed")
            and not log.retried
        )
        if failure != "rate_limit":
            assert (log.finish_reason, log.cached_tokens, log.prompt_tokens, log.completion_tokens) == (
                "stop",
                8,
                100,
                21,
            )
            assert log.latency_ms >= log.ttft_ms >= 0 and not log.response_excerpt


@pytest.mark.parametrize("change", ["material", "expire", "publish"])
def test_background_processing_lease_and_stale_publication(client, decision_topic, monkeypatch, change):
    started, release, verified, publish = Event(), Event(), Event(), Event()
    calls = []
    real = model.call
    verifier = model.verify

    def blocked(*args):
        calls.append(1)
        started.set()
        assert release.wait(5)
        return real(*args)

    def inspect(*args):
        verified.set()
        assert publish.wait(5)
        return verifier(*args)

    monkeypatch.setattr(model, "call", blocked)
    monkeypatch.setattr(model, "verify", inspect)
    body = question()
    url = decision_topic + "/decisions"
    status = url + "/requests/" + body["request_id"]
    initial = data(client.post(url + "?background=true", json=body))
    try:
        assert initial["stage"] == "preparing" and started.wait(5)
        assert data(client.get(status))["stage"] == "calling_llm"
        err(client.post(url, json=body), 409, 40902)
        err(client.post(url, json={**body, "question_text": "改问"}), 409, 40906)
        if change == "expire":
            with client.app.state.db.write() as s:
                s.scalars(
                    select(IdempotencyRecord).filter_by(request_id=body["request_id"])
                ).one().lease_expires_at = utcnow() - timedelta(seconds=1)
            assert data(client.get(status))["error_code"] == 50401
            err(client.post(url, json=body), 504, 50401)
        release.set()
        if change != "expire":
            assert verified.wait(5)
            assert data(client.get(status))["stage"] == "verifying" and data(client.get(url)) == []
        if change == "material":
            mat = data(client.get(decision_topic + "/materials"))[0]
            data(client.patch(f"{API}/materials/{mat['id']}", json={"text": "更正的测试记录。"}))
    finally:
        release.set()
        publish.set()
    deadline = time.monotonic() + 5
    while (state := data(client.get(status)))["status"] == "processing" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(calls) == 1 and (
        (state["stage"] == "succeeded" and state["answer_id"])
        if change == "publish"
        else state["error_code"] == (40904 if change == "material" else 50401)
    )
    assert len(data(client.get(url))) == (1 if change == "publish" else 0)


def test_question_audio_bound_to_topic_and_tts_only_published(client, config, decision_topic, monkeypatch):
    out = BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(bytes(3200))
    rid = uid()
    url = decision_topic + "/question-audio"
    args = dict(data={"request_id": rid}, files={"file": ("问题.wav", out.getvalue())})
    from app.services import asr_client

    raw = "说话人 1：需要检查哪些条件？\nSpeaker 1: 原文提到 Speaker 2: 了吗？"
    monkeypatch.setattr(asr_client, "transcribe", lambda *_: (raw, []))
    speech = data(client.post(url, **args))
    assert speech["raw_text"] == "需要检查哪些条件？\n原文提到 Speaker 2: 了吗？"
    assert speech == data(client.post(url, **args)) and speech["raw_text"]
    err(client.post(url, data={"request_id": uid()}, files={"file": ("坏.wav", b"RIFF")}), 422, 42200)
    err(
        client.post(BASE, json={**METADATA, "raw_text": "独立会议", "speech_job_id": speech["job_id"]}),
        409,
        40903,
    )
    tid = data(client.post(API + "/topics", json={"title": "另一主题"}))["id"]
    alt = f"{API}/topics/{tid}"
    for i in range(3):
        data(client.post(alt + "/materials", json={"title": str(i), "text": "资料"}))
    body = question(speech_job_id=speech["job_id"])
    err(client.post(alt + "/decisions", json=body), 422, 42200)
    answer = data(client.post(decision_topic + "/decisions", json=body))
    with client.app.state.db.read() as s:
        job = s.get(SpeechJob, speech["job_id"])
        assert (job.status, job.final_text, job.purpose) == (
            "confirmed",
            body["question_text"],
            "topic_question",
        )
    url = API + "/speech/tts"
    read = {"decision_answer_id": answer["id"]}
    res = client.post(url, json=read)
    assert res.headers["content-type"] == "audio/wav"
    with wave.open(BytesIO(res.content)) as w:
        assert w.getframerate() == 24000 and w.getnframes() > 0
    err(client.post(url, json={**read, "text": "任意输入"}), 422, 42200)
    err(client.post(url, json={"decision_answer_id": 999}), 404, 40401)
    cfg = config
    cfg.tts_mode = "cloud"
    err(client.post(url, json=read), 503, 50301)
    cfg.tts_api_key = SecretStr("isolated")
    calls = []
    http_client = httpx.Client

    def transport(req):
        calls.append(req)
        if req.url.host == "download.invalid":
            assert "Authorization" not in req.headers
            # 模拟百炼返回未知数据长度的流式 PCM WAV，落盘后应与原文件逐字节相同。
            streaming = bytearray(res.content)
            for offset in (4, streaming.index(b"data") + 4):
                streaming[offset : offset + 4] = bytes([255]) * 4
            return httpx.Response(200, content=bytes(streaming))
        if req.url.path.endswith("/audio/speech"):
            return httpx.Response(200, content=res.content)
        assert json.loads(req.content) == {
            "model": "qwen3-tts-flash",
            "input": {"text": answer["result_json"]["speech_script"], "voice": "Cherry"},
        }
        return httpx.Response(200, json={"output": {"audio": {"url": "https://download.invalid/out.wav"}}})

    monkeypatch.setattr(
        answer_speech.httpx,
        "Client",
        lambda **kwargs: http_client(transport=httpx.MockTransport(transport), **kwargs),
    )
    for _ in range(2):
        assert client.post(url, json=read).content == res.content
    assert len(calls) == 2
    # 已经落盘的旧缓存按实际长度修复，且不会重复请求合成。
    for path in (cfg.storage_dir / "tts_cache").glob("*.wav"):
        legacy = bytearray(path.read_bytes())
        legacy[4:8] = legacy[40:44] = b"\xff" * 4
        path.write_bytes(legacy)
    repaired = client.post(url, json=read)
    assert len(calls) == 2 and repaired.content == res.content
    with wave.open(BytesIO(repaired.content)) as audio:
        assert audio.getnframes() / audio.getframerate() == 0.1
    cfg.tts_provider = "openai_compatible"
    assert client.post(url, json={**read, "format": "wav"}).content == res.content
    assert json.loads(calls[-1].content)["response_format"] == "wav"
    cfg.tts_model = "测试失败"
    for exc, code in [(httpx.ReadTimeout("timed out"), 50401), (httpx.ConnectError("failed"), 50203)]:

        def failing(req):
            raise exc

        monkeypatch.setattr(
            answer_speech.httpx,
            "Client",
            lambda **kwargs: http_client(transport=httpx.MockTransport(failing), **kwargs),
        )
        err(client.post(url, json=read), code // 100, code)
    assert data(client.get(f"{API}/decisions/{answer['id']}")) == answer


def test_consistent_sources_support_judgment_at_five_material_limit(client, decision_topic):
    url = decision_topic + "/materials"
    for m in data(client.get(url)):
        data(client.patch(f"{API}/materials/{m['id']}", json={"text": "工作温度为30度。"}))
    for title in ("复试记录", "签收记录"):
        data(client.post(url, json={"title": title, "text": "工作温度为30度。"}))
    answer = data(client.post(decision_topic + "/decisions", json=question()))
    assert len(answer["material_snapshot_json"]) == 5
    assert answer["judgment_status"] == "sufficient"
    result = answer["result_json"]
    assert result["core_facts"] and not result["conflicts"] and not result["unverified_warnings"]
    assert result["judgment"]["label"] == "inference" and result["next_actions"] == []


def test_decision_ref_realigns_unique_codepoints_and_limits_speech():
    text = "🌑同一句。不同。重复。重复。"

    def ref(q, a, b):
        return dict(material_id=1, material_revision_id=10, quote=q, char_start=a, char_end=b)

    quotes = [
        ref("同一句。", 2, 99),
        ref("重复。", 0, 3),
        ref("没有。", 0, 3),
        {**ref("同一句。", 1, 5), "material_id": 9},
    ]
    valid = ref("同一句。", 1, 5)
    raw = {
        "judgment_status": "sufficient",
        "result_json": dict(
            core_facts=[dict(label="fact", text="事实" + "甲" * 450, source_refs=quotes)],
            supporting_evidence=[],
            conflicts=[
                dict(
                    topic="分歧",
                    summary="冲突摘要" + "乙" * 430,
                    side_a="甲",
                    side_b="乙",
                    side_a_refs=[valid],
                    side_b_refs=[{**valid, "material_id": 2, "material_revision_id": 11}],
                )
            ],
            missing_info_gaps=["缺口" + "丙" * 410],
            judgment=dict(label="inference", summary="判断" + "丁" * 400, stance="审慎"),
            next_actions=[dict(label="recommendation", text="建议" + "戊" * 400)],
            speech_script="长" * 990,
            unverified_warnings=[],
        ),
    }
    _, result = model.verify(raw, {10: (1, text), 11: (2, text)})
    assert [r.model_dump() for r in result.core_facts[0].source_refs] == [valid]
    assert len(result.unverified_warnings) == 3
    assert 0 < len(result.speech_script) <= 350
    assert all(section in result.speech_script for section in ("判断", "事实", "分歧", "缺口", "建议"))


def test_wav_repair_handles_extra_chunks_and_valid_trailing_metadata(tmp_path):
    import struct

    out = BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 24000, 0, "NONE", ""))
        w.writeframes(bytes(960))
    raw = out.getvalue()
    # 前置 JUNK 带奇数字节填充，不能假定 data 长度字段总在偏移 40。
    prefix = b"JUNK" + struct.pack("<I", 3) + b"abc\x00"
    trailing = b"LIST" + struct.pack("<I", 4) + b"INFO"
    packet = bytearray(raw[:12] + prefix + raw[12:] + trailing)
    packet[4:8] = struct.pack("<I", len(packet) - 8)
    path = tmp_path / "片段.wav"
    path.write_bytes(packet)
    answer_speech.repair_wav(path)
    assert path.read_bytes() == packet
    short = bytearray(packet[: -len(trailing)])
    data_offset = short.index(b"data") + 4
    short[data_offset : data_offset + 4] = struct.pack("<I", 10)
    path.write_bytes(short)
    answer_speech.repair_wav(path)
    with wave.open(str(path)) as reader:
        assert reader.getnframes() == 480
