"""用临时录音、内存 Word 和 HTTP 假传输验证校对及云协议。"""
from datetime import timedelta
from io import BytesIO
from uuid import uuid4
import json
import wave

from docx import Document
import httpx
from pydantic import SecretStr
import pytest

from app.db.base import utcnow
from app.models.projects import SpeechJob
from app.services import asr_client
from conftest import BASE, METADATA, create, data, err, gen


def word(empty=False):
    file = BytesIO()
    doc = Document()
    if not empty:
        doc.add_paragraph("会议主题：活动筹备")
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text, table.cell(0, 1).text = "王悦：", "确定预算。"
        doc.add_paragraph("陈晨：收到。")
    doc.save(file)
    return file.getvalue()


@pytest.mark.parametrize("endpoint", ["create", "metadata", "replace"])
@pytest.mark.parametrize("variant", ["normal", "empty", "broken", "large"])
def test_word_inputs(client, config, endpoint, variant):
    blob = word() if variant == "normal" else word(True) if variant == "empty" else b"broken"
    if variant == "large":
        config.max_doc_upload_mb = 1
        blob = b"0" * (1024**2 + 1)
    args = {"files": {"file": ("会议.DOCX", blob)}}
    if endpoint == "create":
        url = BASE
        args["data"] = METADATA
    elif endpoint == "metadata":
        url = BASE + "/extract-metadata"
    else:
        mid = create(client, "旧文")["id"]
        url = f"{BASE}/{mid}/documents"
    response = client.post(url, **args)
    if variant != "normal":
        code = {"empty": 42210, "broken": 42200, "large": 41300}[variant]
        err(response, code // 100, code)
    else:
        result = data(response)
        if endpoint == "create":
            result = data(client.get(f"{BASE}/{result['id']}/document"))
        if endpoint == "metadata":
            assert result["title"]
        else:
            assert result["raw_text"].splitlines() == ["会议主题：活动筹备", "王悦： 确定预算。", "陈晨：收到。"]


def upload(client, mid, rid=None, name="现场.mp3", blob=b"mock sound", **fields):
    return client.post(f"{BASE}/{mid}/audio", data={"request_id": rid or str(uuid4()), **fields},
                       files={"file": (name, blob)})


def shell(client):
    return data(client.post(BASE, json={**METADATA, "input_mode": "audio"}))["id"]


def test_gate_range_uncertain_and_reconfirmation(client, config):
    mid = shell(client)
    assert not data(client.get(f"{BASE}/{mid}"))["has_active_document"]
    err(gen(client, mid), 409, 40905)
    rid = str(uuid4())
    job = data(upload(client, mid, rid))
    jid = job["id"]
    assert job["status"] == "pending_review" and "说话人 2：" in job["raw_text"]
    assert data(upload(client, mid, rid)) == job
    err(upload(client, mid, rid, blob=b"other"), 409, 40906)
    audio = client.get(f"/api/v1/speech/jobs/{jid}/audio", headers={"Range": "bytes=1-3"})
    assert (audio.status_code, audio.content, audio.headers["content-range"]) == (206, b"ock", "bytes 1-3/10")
    assert (config.storage_dir / "audio" / str(mid) / f"{jid}.mp3").read_bytes() == b"mock sound"
    err(gen(client, mid), 409, 40905)
    url = f"{BASE}/{mid}/audio/{jid}:confirm"
    body = dict(final_text="说话人 1：我负责整理报名名单。\n说话人 2：会议决定采用蓝色方案。",
                speaker_map={"说话人 1": "王悦", "说话人 2": "陈晨"}, uncertain_segments=[0])
    doc = data(client.post(url, json=body))
    assert [(s["speaker"], s["uncertain"]) for s in doc["segments"]] == [("王悦", True), ("陈晨", False)]
    saved = data(gen(client, mid))
    assert saved["action_items"][0]["review_hint"] == "转写存疑·建议复核"
    err(client.post(url, json=body), 409, 40908)
    assert data(client.post(url, json={**body, "confirm_overwrite": True}))["version"] == 2
    assert data(client.get(f"{BASE}/{mid}/minutes"))["needs_regenerate"]
    data(upload(client, mid))
    err(gen(client, mid), 409, 40905)
    err(client.post(url, json=body), 409, 40903)
    assert len(data(client.get(f"{BASE}/{mid}/audio/jobs"))) == 2
    assert data(client.get(f"{BASE}/{mid}"))["latest_speech_job_status"] == "pending_review"


def test_limits_and_supported_formats(client, config):
    mid = shell(client)
    limits = data(client.get("/api/v1/system/capabilities"))["limits"]
    assert config.asr_model == "qwen-audio-3.1-asr-flash-filetrans"
    assert set(limits["audio_formats"]) == set("mp3 wav m4a ogg flac aac webm".split())
    err(upload(client, mid, name="test.mp4"), 415, 41500)
    err(upload(client, mid, duration_seconds=limits["max_audio_duration_seconds"] + 1), 413, 41300)
    config.max_audio_duration_seconds = 1
    buf = BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 1, 10, 20, "NONE", ""))
        wav.writeframes(bytes(20))
    err(upload(client, mid, name="test.wav", blob=buf.getvalue()), 413, 41300)
    config.max_audio_upload_mb = 1
    err(upload(client, mid, blob=bytes(1024**2 + 1)), 413, 41300)


@pytest.mark.parametrize("late", ["deadline", "human", "new_attempt"])
def test_late_result(client, config, monkeypatch, late):
    mid = shell(client)
    db = client.app.state.db
    def delayed(*_):
        with db.write() as session:
            job = session.get(SpeechJob, 1)
            if late == "deadline":
                job.lease_expires_at = utcnow() - timedelta(seconds=1)
            elif late == "new_attempt":
                job.attempt_id = str(uuid4())
        if late == "human":
            data(client.post(f"{BASE}/{mid}/audio/1:confirm", json={"final_text": "人工校对。"}))
        return "迟到文本", []
    monkeypatch.setattr(asr_client, "transcribe", delayed)
    res = upload(client, mid)
    err(res, 504 if late == "deadline" else 409, 50401 if late == "deadline" else 40903)
    jid = res.json()["data"]["job_id"]
    job = data(client.get(f"/api/v1/speech/jobs/{jid}"))
    assert job["raw_text"] is None
    if late == "human":
        assert (job["status"], job["final_text"]) == ("confirmed", "人工校对。")
    elif late == "deadline":
        monkeypatch.undo()
        assert data(client.post(f"/api/v1/speech/jobs/{jid}:transcribe"))["status"] == "pending_review"


@pytest.mark.parametrize("fallback", [False, True])
def test_filetrans_protocol(config, tmp_path, monkeypatch, fallback):
    attempts = []
    polls = []
    def upstream(req):
        p = req.url.path
        if req.url.host == "oss.test":
            assert "authorization" not in req.headers
            assert b"name=\"OSSAccessKeyId\"" in req.content and b"test-audio" in req.content
            assert "现场".encode() not in req.content
            return httpx.Response(200)
        if req.url.host == "result.test":
            assert "authorization" not in req.headers
            sentences = [dict(speaker_id=i, begin_time=j*100, end_time=(j+1)*100, text=t)
                         for j, (i,t) in enumerate([(0,"大家好。"),(0,"开始吧。"),(1,"收到"),(1,"已就绪"),(0,"继续。")])]
            return httpx.Response(200, json={"transcripts": [{"sentences": sentences}]})
        assert req.headers["authorization"] == "Bearer fake"
        if p.endswith("/uploads"):
            assert dict(req.url.params) == {"action":"getPolicy","model":config.asr_model}
            return httpx.Response(200,json={"data": dict(upload_dir="prefix", upload_host="https://oss.test",
                oss_access_key_id="id", policy="policy", signature="sig", x_oss_object_acl="private", x_oss_forbid_overwrite="true")})
        if p.endswith("/transcription"):
            body = json.loads(req.content)
            assert body["model"] == config.asr_model and body["input"]["file_urls"][0].startswith("oss://prefix/")
            assert all(req.headers[k] == "enable" for k in ("x-dashscope-async","x-dashscope-ossresourceresolve"))
            assert body["parameters"]["language_hints"] == ["zh"]
            attempts.append(body["parameters"]["diarization_enabled"])
            return httpx.Response(200, json={"output": {"task_id": "sample"}})
        assert p.endswith("/tasks/sample")
        polls.append(p)
        if len(polls) == 1:
            output = {"task_status":"RUNNING"}
        elif fallback and attempts == [True]:
            output = {"task_status":"FAILED","results":[{"message":"diarization requires mono channel"}]}
        else:
            output = {"task_status":"SUCCEEDED","results":[{"transcription_url":"https://result.test/file"}]}
        return httpx.Response(200, json={"output":output})
    config.asr_mode, config.asr_api_key = "cloud", SecretStr("fake")
    original = httpx.Client
    monkeypatch.setattr(asr_client.httpx, "Client", lambda: original(transport=httpx.MockTransport(upstream)))
    path = tmp_path/"现场.mp3"
    path.write_bytes(b"test-audio")
    raw, turns = asr_client.transcribe(config, path, "audio/mpeg")
    assert attempts == ([True, False] if fallback else [True])
    assert raw == "说话人 1：大家好。开始吧。\n说话人 2：收到，已就绪\n说话人 1：继续。"
    assert [(t["start_ms"],t["end_ms"]) for t in turns] == [(0,200),(200,400),(400,500)]


@pytest.mark.parametrize("provider", ["dashscope","openai_compatible"])
def test_sync_provider(config, tmp_path, monkeypatch, provider):
    def upstream(req):
        if provider == "dashscope":
            payload = json.loads(req.content)
            assert payload["parameters"]["format"] == "wav"
            assert payload["input"]["messages"][0]["content"][0]["input_audio"]["data"].startswith("data:audio/wav;base64,")
            return httpx.Response(200,json={"output":{"text":"同步文字"}})
        assert req.url.path.endswith("/audio/transcriptions") and b"sample.wav" in req.content
        return httpx.Response(200,json={"text":"同步文字"})
    config.asr_mode, config.asr_api_key, config.asr_provider = "cloud", SecretStr("fake"), provider
    config.asr_model = "qwen-audio-3.1-asr-flash"
    original = httpx.Client
    monkeypatch.setattr(asr_client.httpx, "Client", lambda: original(transport=httpx.MockTransport(upstream)))
    path = tmp_path / "sample.wav"
    path.write_bytes(b"test")
    assert asr_client.transcribe(config, path, "audio/wav")[0] == "同步文字"


def test_poll_timeout_preserves_upload(client, config, monkeypatch):
    mid = shell(client)
    original = httpx.Client
    def stalled(req):
        if req.url.path.endswith("/uploads"):
            return httpx.Response(200,json={"data":dict(upload_dir="tmp",upload_host="https://files.test",
                policy="p",signature="s",oss_access_key_id="id",x_oss_forbid_overwrite="true",x_oss_object_acl="private")})
        if req.url.host == "files.test":
            return httpx.Response(204)
        if req.url.path.endswith("/transcription"):
            return httpx.Response(200,json={"output":{"task_id":"pending"}})
        return httpx.Response(200,json={"output":{"task_status":"PENDING"}})
    config.asr_mode, config.asr_api_key, config.asr_timeout_seconds = "cloud", SecretStr("fake"), .05
    monkeypatch.setattr(asr_client.httpx, "Client", lambda: original(transport=httpx.MockTransport(stalled)))
    response = upload(client,mid)
    err(response,504,50401)
    jid = response.json()["data"]["job_id"]
    assert data(client.get(f"/api/v1/speech/jobs/{jid}"))["status"] == "failed"
    assert client.get(f"/api/v1/speech/jobs/{jid}/audio").content == b"mock sound"
