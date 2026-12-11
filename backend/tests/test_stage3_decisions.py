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
from app.core.errors import AppError
from app.db.base import utcnow
from app.models import IdempotencyRecord, LLMCallLog
from app.models.decisions import DecisionAnswer
from app.models.projects import SpeechJob
from app.services import answer_speech, llm_client
from app.services import decision_model as model
from app.services.material_files import normalize
from conftest import API, BASE, METADATA, cloud, data, err, round_of, uid
from pydantic import SecretStr
from sqlalchemy import select
from test_stage3_materials import office, pdf


def question(**parts):
    return {"request_id": uid(), "question_text": "工作温度的证据是否一致？", **parts}


def test_decision_prompt_distinguishes_superseded_plans_from_cross_party_conflicts():
    assert model.VERSION == "decision-v7"
    assert "最新材料的记录日期为观察日" in model.PROMPT and "尚未到期的任务不能称为逾期" in model.PROMPT
    assert "尚未批准或尚无执行条件" in model.PROMPT and "材料明文禁止" in model.PROMPT
    assert "引文本身须直接包含本侧主张的核心数值、期限或约束" in model.PROMPT
    assert "行动项状态只反映该场会议当时的记录" in model.PROMPT and "后续会议或最新材料" in model.PROMPT
    assert "next_actions" in model.PROMPT and "禁止性条款和硬约束" in model.PROMPT
    assert "核对全部当前生效材料" in model.PROMPT
    assert "conflicts 必须返回空数组 []" in model.PROMPT
    assert "按时间顺序写入 core_facts" in model.PROMPT and "不得列入 conflicts" in model.PROMPT
    assert "并行生效" in model.PROMPT and "尚未解决" in model.PROMPT
    assert "同一主体" not in model.PROMPT
    assert "同一项目或事项" in model.PROMPT and "并列双方原话与各自出处" in model.PROMPT
    assert "不同参与方" in model.PROMPT and "必须列入 conflicts" in model.PROMPT
    assert "side_a_refs 与 side_b_refs 合计须引用至少两份不同材料" in model.PROMPT
    assert "分别引用双方约束的原始出处" in model.PROMPT and "同一份汇总材料" in model.PROMPT


def test_ref_merges_are_scoped_to_one_item_or_conflict_side():
    sixth, seventh, eighth = "勘察完成。", "供电已核实。", "设备就绪，核对清单后，可以交付。"
    text, segments = normalize("背景。\n" * 5 + "\n".join([sixth, seventh, eighth]))
    # 两份材料在相同坐标出现相同文字，仍须能分别跳回各自原文。
    locked = {11: (1, text, segments), 22: (2, text, segments)}

    def cite(quote, material=1):
        return dict(material_id=material, material_revision_id=11 * material, quote=quote)

    clauses = [cite("可以交付。"), cite("设备就绪")]
    raw = model.mock("综合判断", [])
    body = raw["result_json"]
    fact_refs = [clauses[0], cite(sixth), cite("设备就绪", 2), clauses[1]]
    evidence_refs = [cite(sixth + "\n" + seventh), cite("核实。\n设备就绪"), cite(eighth), cite("核对清单")]
    body["core_facts"] = [dict(label="fact", text="设备可交付", source_refs=fact_refs)]
    body["supporting_evidence"] = [dict(text="现场核查", source_refs=evidence_refs)]
    body["conflicts"] = [
        dict(topic="交付条件", summary="需核对适用条件", side_a="设备状态", side_a_refs=clauses,
             side_b="现场记录", side_b_refs=[cite("可以交付。"), cite(sixth, 2)])
    ]

    _, result = model.verify(raw, locked)

    def check(refs, expected):
        assert [(r.material_id, r.quote, r.location) for r in refs] == expected
        assert all(text[r.char_start:r.char_end] == r.quote for r in refs)

    merged = (1, eighth, "第 8 段")
    check(result.core_facts[0].source_refs, [merged, (1, sixth, "第 6 段"), (2, "设备就绪", "第 8 段")])
    check(result.supporting_evidence[0].source_refs, [(1, "\n".join([sixth, seventh, eighth]), "第 6 段–第 8 段")])
    check(result.conflicts[0].side_a_refs, [merged])
    check(result.conflicts[0].side_b_refs, [(1, "可以交付。", "第 8 段"), (2, sixth, "第 6 段")])
    assert not result.unverified_warnings


def test_expanded_ref_rechecks_previously_disjoint_ranges():
    text, segments = normalize("开始。待查。结束。")
    # 中间的分句没有位置标签。首尾合并后覆盖它，须重新检查先入列的中间引文。
    segments[1]["location"] = ""
    order = [segments[1], segments[0], segments[2]]
    refs = [dict(material_id=1, material_revision_id=11, quote=s["text"]) for s in order]
    raw = model.mock("综合判断", [])
    raw["result_json"]["core_facts"] = [dict(label="fact", text="进展记录", source_refs=refs)]
    _, result = model.verify(raw, {11: (1, text, segments)})
    [merged] = result.core_facts[0].source_refs
    assert (merged.char_start, merged.char_end, merged.quote, merged.location) == (0, len(text), text, "第 1 段")


def test_published_ref_locations_follow_verified_segments(client, config, monkeypatch):
    tid = data(client.post(API + "/topics", json={"title": "交付核查"}))["id"]
    url = f"{API}/topics/{tid}"
    note = {"title": "记录", "text": "初检说明。\n🌑工位就绪。试验通过。\n允许交付。"}
    data(client.post(url + "/materials", json=note))
    for name, blob in (("试验.pdf", pdf(["First", "Second"])), ("台账.xlsx", office("xlsx"))):
        data(client.post(url + "/materials/upload", files={"file": (name, blob)}))

    quotes = {
        "记录": ["试验通过。", "🌑工位就绪。试验通过。", "试验通过。 允许交付。"],
        "试验.pdf": ["Second"],
        "台账.xlsx": ["模块 | 32"],
    }

    def respond(payload, _):
        raw = model.mock(payload["question"], payload["materials"])
        facts = []
        for doc in payload["materials"]:
            for quote in quotes[doc["title"]]:
                # 模型给出错误坐标和位置，最终标签须依据校准后的原文区间。
                ref = dict(
                    material_id=doc["material_id"], material_revision_id=doc["material_revision_id"],
                    quote=quote, char_start=0, char_end=1, location="第 99 页",
                )
                facts.append(dict(label="fact", text=quote, source_refs=[ref]))
        raw["result_json"]["core_facts"] = facts
        return raw

    cloud(monkeypatch, config, respond)
    answer = data(client.post(url + "/decisions", json=question()))
    refs = [fact["source_refs"][0] for fact in answer["result_json"]["core_facts"]]
    assert {r["quote"]: r["location"] for r in refs} == {
        "试验通过。": "第 2 段",
        "🌑工位就绪。试验通过。": "第 2 段",
        "试验通过。\n允许交付。": "第 2 段–第 3 段",
        "Second": "[第 2 页] 第 4 段",
        "模块 | 32": "[工作表 温控] 第 4 段",
    }
    assert data(client.get(f"{API}/decisions/{answer['id']}")) == answer


def test_historical_answer_without_ref_locations(client, decision_topic):
    answer = data(client.post(decision_topic + "/decisions", json=question()))
    result = answer["result_json"]
    refs = [
        ref
        for item in result["core_facts"] + result["supporting_evidence"] + result["conflicts"]
        for key in ("source_refs", "side_a_refs", "side_b_refs")
        for ref in item.get(key, [])
    ]
    # 保存旧格式的 JSON，分别通过历史详情与列表核对读出的默认值。
    for ref in refs:
        assert ref.pop("location")
    with client.app.state.db.write() as session:
        session.get(DecisionAnswer, answer["id"]).result_json = result
    for ref in refs:
        ref["location"] = ""
    assert data(client.get(f"{API}/decisions/{answer['id']}")) == answer
    assert data(client.get(decision_topic + "/decisions")) == [answer]


def test_published_evidence_is_immutable_and_replayable(client, decision_topic):
    url = decision_topic + "/decisions"
    body = question()
    err(client.post(url, json={**body, "reasoning": "额外请求字段"}), 422, 42200)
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


@pytest.mark.parametrize("has_valid_facts", [True, False])
def test_grounding_retracts_invalid_refs_and_downgrades_only_without_facts(
    client, decision_topic, monkeypatch, config, has_valid_facts
):
    judgment = dict(label="inference", summary="两份材料的温度口径仍需核对。", stance="待复核")
    actions = [dict(label="recommendation", text="核对试验与设计采用的温度口径。")]

    def respond(payload, _):
        raw = model.mock(payload["question"], payload["materials"])
        r = raw["result_json"]
        f = r["core_facts"][0]
        ref = f["source_refs"][0]
        # 唯一引文可回填坐标，伪造的引文、材料或版本必须撤出。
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
        if not has_valid_facts:
            r["core_facts"] = r["core_facts"][-1:]
        r["judgment"], r["next_actions"] = judgment, actions
        r["speech_script"] = "伪造的审定结果"
        raw["judgment_status"] = "sufficient"
        return raw

    calls = cloud(monkeypatch, config, respond)
    answer = data(client.post(decision_topic + "/decisions", json=question()))
    r = answer["result_json"]
    assert len(calls) == 1
    assert len(r["conflicts"]) == 1 and len(r["unverified_warnings"]) >= 6
    assert "伪造" not in str(r["core_facts"]) + r["speech_script"]
    if has_valid_facts:
        assert answer["judgment_status"] == "sufficient"
        assert r["core_facts"][0]["source_refs"][0]["char_start"] == 8
        assert r["judgment"] == judgment and r["next_actions"] == actions
    else:
        assert answer["judgment_status"] == "insufficient_evidence"
        assert r["judgment"]["summary"] == "现有可核对的事实不足以支持原判断。"
        assert r["core_facts"] == [] and r["next_actions"] == []


def test_length_guard_and_no_relevant_facts(client, config, decision_topic):
    url = decision_topic + "/decisions"
    a = data(client.post(url, json=question(question_text="鱼类品种？")))
    assert a["judgment_status"] == "insufficient_evidence" and not a["result_json"]["core_facts"]
    config.t3_max_context_chars = 15
    err(client.post(url, json=question()), 413, 41300)
    with client.app.state.db.read() as s:
        assert len(s.scalars(select(LLMCallLog)).all()) == 1


@pytest.mark.parametrize(
    ("thinking", "replies"),
    [
        (False, ("success",)),
        (False, ("fenced_defaults",)),
        (False, ("extra_keys",)),
        (False, ("invalid", "invalid")),
        (False, ("wrong_structure", "wrong_structure")),
        (False, ("missing_stance", "missing_stance")),
        (True, ("bad_label", "bad_label")),
        (False, ("bad_type", "success")),
        (True, ("length_empty", "success")),
        (True, ("length_with_json", "success")),
        (True, ("empty", "success")),
        (True, ("invalid", "success")),
        (False, ("invalid", "success")),
    ],
)
def test_decision_stream_recovery_usage_and_replay(
    client, config, decision_topic, monkeypatch, thinking, replies
):
    assert config.llm_decision_enable_thinking is False
    config.llm_decision_enable_thinking = thinking
    config.llm_mode, config.llm_api_key, config.llm_decision_model = (
        "openai",
        SecretStr("isolated"),
        "decision-test",
    )
    calls = []

    class Stream(list):
        def close(self):
            pass

    def complete(**options):
        reply = replies[len(calls)]
        calls.append(options)
        payload = json.loads(options["messages"][1]["content"])
        raw = model.mock(payload["question"], payload["materials"])
        result = raw["result_json"]
        if reply == "extra_keys":
            result["reasoning"] = "尚未核对的附注"
            result["supporting_evidence"][0].update(source_refs_note="尚未核对的附注", label="依据")
            result["core_facts"][0]["extra_note"] = "尚未核对的附注"
            result["core_facts"][0]["source_refs"][0]["comment"] = "尚未核对的附注"
            for section in (result["judgment"], result["conflicts"][0], result["next_actions"][0]):
                section["comment"] = "尚未核对的附注"
        if reply == "missing_stance":
            del result["judgment"]["stance"]
        if reply == "bad_label":
            result["judgment"]["label"] = "内部草稿值"
        if reply == "bad_type":
            result["core_facts"][0]["text"] = {"原始值": "内部草稿值"}
        if reply == "wrong_structure":
            raw["result_json"]["conflicts"] = {}
        if reply == "fenced_defaults":
            result = raw["result_json"]
            for key in ("speech_script", "unverified_warnings"):
                del result[key]
            for item in [*result["core_facts"], result["judgment"], *result["next_actions"]]:
                del item["label"]
        content = json.dumps(raw)
        if reply == "fenced_defaults":
            content = "`" * 3 + "json\n" + content + "\n" + "`" * 3
        elif reply == "invalid":
            content = "<bad JSON>"
        elif reply in ("empty", "length_empty"):
            content = ""
        finish = "length" if reply.startswith("length_") else "stop"
        usage = SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=21 * len(calls),
            prompt_tokens_details=SimpleNamespace(cached_tokens=8),
        )
        chunks = [
            SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        delta=SimpleNamespace(content=t, reasoning_content="推理草稿"), finish_reason=f
                    )
                ],
                usage=None,
            )
            for t, f in [(content[:5], None), (content[5:], finish)]
        ]
        return Stream(chunks + [SimpleNamespace(choices=[], usage=usage)])

    stub = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=complete)), close=lambda: None
    )
    monkeypatch.setattr(llm_client, "build_client", lambda _: stub)
    url, body = decision_topic + "/decisions", question()
    success = ("success", "fenced_defaults", "extra_keys")
    for _ in range(2):
        response = client.post(url, json=body)
        if replies[-1] in success:
            answer = data(response)
            assert answer["model_name"] == "decision-test"
            if replies[-1] == "extra_keys":
                with client.app.state.db.read() as s:
                    saved = s.get(DecisionAnswer, answer["id"]).result_json
                assert saved == answer["result_json"] and "尚未核对的附注" not in str(saved)
                assert "label" not in saved["supporting_evidence"][0]
                assert saved["core_facts"][0]["source_refs"] and saved["conflicts"][0]["side_b_refs"]
        else:
            err(response, 502, 50201)
            progress = data(client.get(url + "/requests/" + body["request_id"]))
            assert (progress["stage"], progress["error_code"], progress["answer_id"]) == (
                "failed",
                50201,
                None,
            )

    assert [c["extra_body"]["enable_thinking"] for c in calls] == (
        [thinking, False] if len(replies) == 2 else [thinking]
    )
    assert all(c["stream"] for c in calls) and config.llm_decision_enable_thinking == thinking
    assert len(data(client.get(url))) == int(replies[-1] in success)
    if len(calls) == 2:
        prompt = calls[1]["messages"][0]["content"]
        hint = prompt.removeprefix(calls[0]["messages"][0]["content"])
        assert "结构校验" in hint and len(hint) < 500 and "内部草稿值" not in hint
        field = {"wrong_structure": "result_json.conflicts", "missing_stance": "result_json.judgment.stance",
                 "bad_label": "result_json.judgment.label", "bad_type": "result_json.core_facts.0.text",
                 "invalid": "JSON 在第"}.get(replies[0])
        if field:
            assert field in hint
    with client.app.state.db.read() as s:
        logs = s.scalars(select(LLMCallLog).order_by(LLMCallLog.attempt_no)).all()
        assert len(logs) == len(calls) and len({log.trace_id for log in logs}) == 1
        for i, (log, reply) in enumerate(zip(logs, replies, strict=True), 1):
            assert (log.attempt_no, log.retried, log.status, log.error_category) == (
                i,
                i == 2,
                "success" if reply in success else "failed",
                None if reply in success else "50201",
            )
            finish = "length" if reply.startswith("length_") else "stop"
            assert (log.finish_reason, log.cached_tokens, log.prompt_tokens, log.completion_tokens) == (
                finish,
                8,
                100,
                21 * i,
            )
            assert log.response_excerpt is None and log.latency_ms >= 0
            if reply in ("length_empty", "empty"):
                assert log.ttft_ms is None
            else:
                assert log.latency_ms >= log.ttft_ms >= 0


@pytest.mark.parametrize(
    ("status", "code"), [(429, 42901), (413, 41300), (403, 50301), (504, 50401), (422, 42200)]
)
def test_decision_provider_error_keeps_classification(
    client, config, decision_topic, monkeypatch, status, code
):
    config.llm_mode, config.llm_api_key = "openai", SecretStr("isolated")
    calls = []

    def fail(*args):
        calls.append(1)
        exc = RuntimeError("供应商原始内容")
        exc.status_code = status
        raise exc

    monkeypatch.setattr(llm_client, "build_client", lambda _: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(llm_client, "_read_completion", fail)
    body = question()
    for _ in range(2):
        err(client.post(decision_topic + "/decisions", json=body), code // 100, code)
    assert len(calls) == 1
    with client.app.state.db.read() as s:
        log = s.scalars(select(LLMCallLog)).one()
        assert (log.attempt_no, log.retried, log.status, log.error_category) == (
            1,
            False,
            "failed",
            str(code),
        )
        assert log.response_excerpt is None and "供应商原始内容" not in log.error_message


@pytest.mark.parametrize(
    ("single_timeout", "durations", "expected_deadlines", "error_code"),
    [
        (8, (6, 2), [108, 110], None),  # 每次限制 8 秒，两次共享 10 秒。
        (8, (6, 5), [108, 110], 50401),  # 第二次的迟到结果不能返回成功。
        (30, (9.5,), [110], 50201),  # 首次失败后剩余不足一秒，保留格式错误。
    ],
)
def test_decision_recovery_shares_total_deadline(
    client, config, monkeypatch, single_timeout, durations, expected_deadlines, error_code
):
    now, deadlines = [100.0], []
    monkeypatch.setattr(model, "time", SimpleNamespace(monotonic=lambda: now[0]))
    config.llm_mode, config.llm_api_key = "openai", SecretStr("isolated")
    config.llm_timeout_seconds = single_timeout
    monkeypatch.setattr(llm_client, "build_client", lambda _: SimpleNamespace(close=lambda: None))

    def respond(_client, _config, _messages, deadline, _stats):
        now[0] += durations[len(deadlines)]
        deadlines.append(deadline)
        return "" if len(deadlines) == 1 else json.dumps(model.mock("综合判断", []))

    monkeypatch.setattr(llm_client, "_read_completion", respond)

    def call():
        return model.call(client.app.state.db, config, 1, "综合判断", [], "{}", 10)

    if error_code:
        with pytest.raises(AppError) as error:
            call()
        assert error.value.code == error_code
    else:
        assert call()["judgment_status"] == "insufficient_evidence"
    assert deadlines == expected_deadlines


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


def test_tts_upstream_rate_limit_leaves_no_cached_audio(client, config, decision_topic, monkeypatch):
    answer = data(client.post(decision_topic + "/decisions", json=question()))
    config.tts_mode = "cloud"
    config.tts_api_key = SecretStr("isolated")
    transport = httpx.MockTransport(lambda req: httpx.Response(429))
    http_client = httpx.Client
    monkeypatch.setattr(answer_speech.httpx, "Client", lambda **kw: http_client(transport=transport, **kw))

    response = client.post(API + "/speech/tts", json={"decision_answer_id": answer["id"]})
    err(response, 429, 42901)
    assert not any((config.storage_dir / "tts_cache").iterdir())
    assert data(client.get(f"{API}/decisions/{answer['id']}")) == answer


def test_mock_zero_pending_counts_preserve_sources_and_real_gaps(client):
    tid = data(client.post(API + "/topics", json={"title": "校验交接"}))["id"]
    topic = f"{API}/topics/{tid}"
    for text in ("系统复核已完成。", "报告已经归档。"):
        data(client.post(topic + "/materials", json={"title": text, "text": text}))
    _, minutes = round_of(client, "林安：我负责归档校验结果。\n周宁：我负责复核运行记录。")
    assert "共 2 项，另有 0 项待确认" in minutes["summary"]
    snapshot = data(
        client.post(
            topic + "/materials", json={"source_format": "minutes", "source_minutes_id": minutes["id"]}
        )
    )
    first = f"{API}/materials/{snapshot['id']}"

    def analyze():
        return data(client.post(topic + "/decisions", json=question(question_text="请综合判断行动待办。")))

    answer = analyze()
    result = answer["result_json"]
    assert answer["judgment_status"] == "sufficient" and len(result["core_facts"]) == 3
    assert result["missing_info_gaps"] == result["conflicts"] == result["unverified_warnings"] == []

    for line, has_gap in (
        ("复核共0项待确认，目前无待确认事项，台账暂无待确认项。", False),
        ("另有10项待确认。", True),
        ("该组有0项待确认，另一组待确认：接收日期。", True),
        ("暂无待确认事项，但材料未提供验收单，尚缺签字。", True),
    ):
        data(client.patch(first, json={"text": line}))
        answer = analyze()
        result = answer["result_json"]
        assert answer["judgment_status"] == ("insufficient_evidence" if has_gap else "sufficient")
        assert result["missing_info_gaps"] == ([line] if has_gap else [])
        assert result["conflicts"] == result["unverified_warnings"] == []
        facts = result["core_facts"]
        assert len(facts) == 3 and any(f["source_refs"][0]["quote"] == line for f in facts)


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


def test_decision_refs_locate_and_deduplicate_codepoint_slices_and_limit_speech():
    text = "🌑同一句。不同。重复。重复。温控 \t\n 上限。另 一处。另\t一处。"

    def ref(q, a, b):
        return dict(material_id=1, material_revision_id=10, quote=q, char_start=a, char_end=b)

    first, second = text.index("重复。"), text.rindex("重复。")
    quotes = [
        ref("同一句。", 2, 99),
        ref("重复。", second - 1, 99),
        ref("重复。", second, second + 3),
        ref("重复。", None, None),
        ref("重复。", "未知", None),
        ref("温控 上限。", 0, 3),
        ref("温控上限。", 0, 3),
        ref("另一处。", 0, 3),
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
                    side_a_refs=[valid, valid],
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
    _, result = model.verify(raw, {10: (1, text, []), 11: (2, text, [])})
    refs = result.core_facts[0].source_refs
    assert [(r.char_start, r.quote) for r in refs] == [
        (1, "同一句。"), (second, "重复。"), (first, "重复。"), (text.index("温控"), "温控 \t\n 上限。")
    ]
    assert all(text[r.char_start:r.char_end] == r.quote for r in refs)
    assert [r.model_dump() for r in result.conflicts[0].side_a_refs] == [{**valid, "location": ""}]
    assert len(result.unverified_warnings) == 3
    assert 0 < len(result.speech_script) <= 350
    assert all(section in result.speech_script for section in ("判断", "事实", "分歧", "缺口", "建议"))


def test_speech_summary_keeps_conflict_quantities_and_clean_sentence_endings():
    for limit in (6, 9):
        assert model.brief("上限为125.5千克且不可超出", limit) == "上限为…"
    comparison = "每批至少交付125.5千克，现有条件仅能交付104千克，差额为21.5千克"
    conflict = SimpleNamespace(summary="经各方逐项核对，" * 40 + comparison + "；", side_a="需求侧已提交规格",
                               side_b="执行侧已核实产能")
    result = SimpleNamespace(judgment=SimpleNamespace(summary="当前条件不足；"), core_facts=[SimpleNamespace(text="双方已复核！")],
                             conflicts=[conflict], missing_info_gaps=["增量条件待核实？"], next_actions=[SimpleNamespace(text="复核余量、")])
    script = model.speech_summary(result)
    assert comparison + "。" in script and len(script) <= 350
    assert not any(mark + "。" in script for mark in "。；;！？，、 ")
    conflict.summary = "需求与产能尚未对齐"
    conflict.side_a = "经合同双方逐项核实，本期验收时每批交付数量至少为125.5千克"
    conflict.side_b = "依据本期验收窗口，产能上限为104千克"
    assert all(side in model.speech_summary(result) for side in (conflict.side_a, conflict.side_b))


@pytest.mark.parametrize("recover", [True, False])
def test_corrupt_tts_cache_is_evicted_and_synthesized_once(client, config, decision_topic, monkeypatch, recover):
    answer = data(client.post(decision_topic + "/decisions", json=question()))
    url, body = API + "/speech/tts", {"decision_answer_id": answer["id"]}
    audio = client.post(url, json=body).content
    path, = (config.storage_dir / "tts_cache").glob("*.wav")
    broken = b"RIFF" + bytes(4) + b"WAVE"
    path.write_bytes(broken if recover else b"bad header")
    calls = []

    def synthesize(cfg, text, voice, fmt, destination):
        calls.append(destination)
        assert not path.exists()
        destination.write_bytes(audio if recover else broken)

    monkeypatch.setattr(answer_speech, "synthesize", synthesize)
    response = client.post(url, json=body)
    if recover:
        assert response.status_code == 200 and response.content == audio
        assert client.post(url, json=body).content == path.read_bytes() == audio
    else:
        err(response, 502, 50203)
        assert not path.exists()
    assert len(calls) == 1 and not calls[0].exists()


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
