"""用临时录音、内存 Word 和 HTTP 假传输验证校对及云协议。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
from uuid import uuid4
import json
import wave

from docx import Document
import httpx
from pydantic import SecretStr
import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import Minutes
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


@pytest.mark.parametrize("endpoint", ["create", "metadata", "replace", "parse"])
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
    elif endpoint in ("metadata", "parse"):
        url = BASE + ("/parse-document" if endpoint == "parse" else "/extract-metadata")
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
        if endpoint == "parse":
            assert result["char_count"] == len(result["raw_text"]) and result["filename"] == "会议.DOCX"
            assert data(client.get(BASE)) == []
        if endpoint == "metadata":
            assert result["title"]
        else:
            assert result["raw_text"].splitlines() == ["会议主题：活动筹备", "王悦： 确定预算。", "陈晨：收到。"]


MP3 = b"\xff\xfb\x90\x00" + bytes(413)


def upload(client, mid, rid=None, name="现场.mp3", blob=MP3, **fields):
    url = f"{BASE}/{mid}/audio" if mid is not None else "/api/v1/speech/transcribe"
    return client.post(url, data={"request_id": rid or str(uuid4()), **fields},
                       files={"file": (name, blob)})


def shell(client):
    return data(client.post(BASE, json={**METADATA, "input_mode": "audio"}))["id"]


def test_upload_without_asr_configuration_creates_no_job_or_file(client, config):
    config.asr_mode = "cloud"
    tid = data(client.post("/api/v1/topics", json={"title": "本次评估"}))["id"]
    for endpoint in ("/api/v1/speech/transcribe", f"{BASE}/{shell(client)}/audio", f"/api/v1/topics/{tid}/question-audio"):
        response = client.post(endpoint, data={"request_id": str(uuid4())}, files={"file": ("问题.mp3", MP3)})
        err(response, 503, 50301)
        assert response.json()["data"] is None
    with client.app.state.db.read() as s:
        assert s.scalar(select(SpeechJob.id)) is None
    assert not (config.storage_dir / "audio").exists()


@pytest.mark.parametrize(("status", "code"), [(401, 50301), (403, 50301), (429, 42901), (500, 50202)])
def test_asr_upstream_status_preserves_retryable_job(client, config, monkeypatch, status, code):
    original = httpx.Client
    def upstream(req):
        if req.url.path.endswith("/uploads"):
            return httpx.Response(200, json={"data": dict(upload_dir="tmp", upload_host="https://files.test",
                policy="p", signature="s", oss_access_key_id="id", x_oss_forbid_overwrite="true", x_oss_object_acl="private")})
        if req.url.host == "files.test":
            return httpx.Response(204)
        return httpx.Response(status, content=b"upstream error")
    config.asr_mode, config.asr_api_key = "cloud", SecretStr("fake")
    monkeypatch.setattr(asr_client.httpx, "Client", lambda: original(transport=httpx.MockTransport(upstream)))
    response = upload(client, None)
    err(response, code // 100, code)
    job = data(client.get(f"/api/v1/speech/jobs/{response.json()['data']['job_id']}"))
    assert job["status"] == "failed" and job["error_code"] == code


def test_parse_text_before_meeting(client, config):
    config.t1_max_chars = 4
    def parse(name, blob):
        return client.post(BASE + "/parse-document", files={"file": (name, blob)})
    assert data(parse("记录.TXT", "会😀\n文".encode("utf-8-sig"))) == {
        "filename": "记录.TXT", "raw_text": "会😀\n文", "char_count": 4}
    err(parse("记录.pptx", b"test"), 415, 41500)
    err(parse("记录.txt", b"\xff"), 422, 42200)
    err(parse("记录.txt", b" \r\n"), 422, 42210)
    err(parse("记录.txt", b"12345"), 413, 41300)
    assert data(client.get(BASE)) == []


def test_draft_retry_playback_and_atomic_creation(client, config, monkeypatch):
    rid = str(uuid4())
    def fail(*_):
        raise AppError(502, 50202, "模拟转写失败")
    with monkeypatch.context() as patch:
        patch.setattr(asr_client, "transcribe", fail)
        response = upload(client, None, rid)
    err(response, 502, 50202)
    jid = response.json()["data"]["job_id"]
    url = f"/api/v1/speech/jobs/{jid}"
    job = data(client.get(url))
    assert job["status"] == "failed" and job["meeting_id"] is None
    assert (config.storage_dir / "audio" / "drafts" / f"{jid}.mp3").read_bytes() == MP3
    audio = client.get(url + "/audio", headers={"Range": "bytes=1-3"})
    assert audio.status_code == 206 and audio.content == MP3[1:4]
    body = dict(**METADATA, raw_text="说话人 1：我负责整理报名名单。\n说话人 2：会议决定采用蓝色方案。",
                speaker_map={"说话人 1": "王悦", "说话人 2": "陈晨"}, uncertain_segments=[0], speech_job_id=jid)
    err(client.post(BASE, json=body), 409, 40903)
    retried = data(client.post(url + ":transcribe"))
    assert retried["id"] == jid and retried["status"] == "pending_review"
    assert data(upload(client, None, rid)) == retried
    err(client.post(BASE, json={**body, "uncertain_segments": [99]}), 422, 42213)
    err(client.post(BASE, json={**body, "speech_job_id": jid + 1}), 404, 40401)
    err(client.post(BASE, json={**body, "project_id": 999}), 404, 40401)
    assert data(client.get(BASE)) == [] and data(client.get(url))["meeting_id"] is None

    # 两个建会请求同时认领草稿，失败方的会议与原文一起回滚。
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: client.post(BASE, json=body), range(2)))
    first, duplicate = sorted(responses, key=lambda r: r.status_code)
    meeting = data(first)
    err(duplicate, 409, 40903)
    assert data(client.get(BASE)) == [meeting]
    assert meeting["latest_speech_job_status"] == "confirmed" and meeting["has_active_document"]
    mid = meeting["id"]
    doc = data(client.get(f"{BASE}/{mid}/document"))
    confirmed, = data(client.get(f"{BASE}/{mid}/audio/jobs"))
    assert doc["version"] == 1 and confirmed["confirmed_document_id"] == doc["id"]
    assert confirmed["meeting_id"] == mid and confirmed["speaker_map_json"] == body["speaker_map"]
    assert confirmed["final_text"] == doc["raw_text"] == "王悦：我负责整理报名名单。\n陈晨：会议决定采用蓝色方案。"
    assert [(s["speaker"], s["uncertain"]) for s in doc["segments"]] == [("王悦", True), ("陈晨", False)]
    assert data(gen(client, mid))["document_id"] == doc["id"]
    updated = data(client.post(f"{BASE}/{mid}/audio/{jid}:confirm",
                               json={"final_text": "陈晨：重新核对的结论。", "confirm_overwrite": True}))
    assert updated["version"] == 2 and client.get(url + "/audio").content == MP3


def test_replace_document_claims_draft_only_after_confirmation(client):
    mid = create(client, "会议决定沿用原方案。")["id"]
    base = f"{BASE}/{mid}"
    first = data(client.get(base + "/document"))
    data(gen(client, mid))
    jid = data(upload(client, None))["id"]
    job_url = f"/api/v1/speech/jobs/{jid}"
    body = dict(raw_text="说话人 1：会议决定调整日期。", speech_job_id=jid,
                speaker_map={"说话人 1": "陈晨"}, uncertain_segments=[0])
    err(client.post(base + "/documents", json=body), 409, 40908)
    assert data(client.get(job_url))["meeting_id"] is None
    confirmed = {**body, "confirm_overwrite": True}
    err(client.post(base + "/documents", json={**confirmed, "uncertain_segments": [5]}), 422, 42213)
    err(client.post(base + "/documents", json={**confirmed, "speech_job_id": jid + 100}), 404, 40401)
    assert data(client.get(base + "/document")) == first
    assert not data(client.get(base + "/minutes"))["needs_regenerate"]
    assert data(client.get(job_url))["status"] == "pending_review"

    # 即便另一个录音较晚上传，本次刚保存的录音才是新版原文对应的重校入口。
    other = data(upload(client, mid))
    doc = data(client.post(base + "/documents", json=confirmed))
    job, previous = data(client.get(base + "/audio/jobs"))
    assert previous["id"] == other["id"] and job["id"] == jid
    assert job["status"] == data(client.get(base))["latest_speech_job_status"] == "confirmed"
    assert job["meeting_id"] == mid and job["confirmed_document_id"] == doc["id"]
    assert doc["version"] == 2 and doc["raw_text"] == job["final_text"] == "陈晨：会议决定调整日期。"
    assert job["speaker_map_json"] == body["speaker_map"] and doc["segments"][0]["uncertain"]
    minutes = data(client.get(base + "/minutes"))
    assert minutes["needs_regenerate"] and minutes["document_id"] == first["id"]
    assert data(client.get(f"{base}/documents/{first['id']}"))["raw_text"] == first["raw_text"]
    assert client.get(job_url + "/audio", headers={"Range": "bytes=0-2"}).status_code == 206
    err(client.post(base + "/documents", json=confirmed), 409, 40903)
    assert data(client.get(base + "/document")) == doc
    assert data(client.post(f"{base}/audio/{jid}:confirm", json={
        "final_text": "陈晨：再次校对。", "confirm_overwrite": True}))["version"] == 3


def test_concurrent_document_claim_keeps_losing_meeting_unchanged(client):
    mids = [create(client, "旧原文。")["id"] for _ in range(2)]
    jid = data(upload(client, None))["id"]
    body = dict(raw_text="校对稿。", speech_job_id=jid, speaker_map=None, uncertain_segments=None)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda mid: client.post(f"{BASE}/{mid}/documents", json=body), mids))
    assert sorted(r.status_code for r in results) == [200, 409]
    job = data(client.get(f"/api/v1/speech/jobs/{jid}"))
    for mid, response in zip(mids, results):
        doc = data(client.get(f"{BASE}/{mid}/document"))
        if mid == job["meeting_id"]:
            assert doc == data(response) and doc["version"] == 2
            assert doc["id"] == job["confirmed_document_id"] and job["speaker_map_json"] == {}
        else:
            err(response, 409, 40903)
            assert doc["version"] == 1 and doc["raw_text"] == "旧原文。"


def test_gate_range_uncertain_and_reconfirmation(client, config):
    mid = shell(client)
    assert not data(client.get(f"{BASE}/{mid}"))["has_active_document"]
    err(gen(client, mid), 409, 40905)
    rid = str(uuid4())
    job = data(upload(client, mid, rid))
    jid = job["id"]
    assert job["status"] == "pending_review" and "说话人 2：" in job["raw_text"]
    assert data(upload(client, mid, rid)) == job
    err(upload(client, mid, rid, blob=MP3 + b"other"), 409, 40906)
    audio = client.get(f"/api/v1/speech/jobs/{jid}/audio", headers={"Range": "bytes=1-3"})
    assert (audio.status_code, audio.content, audio.headers["content-range"]) == (206, MP3[1:4], f"bytes 1-3/{len(MP3)}")
    assert (config.storage_dir / "audio" / str(mid) / f"{jid}.mp3").read_bytes() == MP3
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
    assert client.get(f"/api/v1/speech/jobs/{jid}/audio").content == MP3


@pytest.mark.parametrize("entry", ["json", "multipart", "upload", "meeting_audio", "job"])
@pytest.mark.parametrize("version", ["document_id", "revision_no"])
def test_replace_rejects_stale_version_even_with_overwrite(client, entry, version):
    mid = create(client, "初稿")["id"]
    base = f"{BASE}/{mid}"
    first = data(client.get(base + "/document"))
    url = base + "/documents"
    fields = dict(confirm_overwrite=True, expected_document_id=first["id"])
    if version == "document_id":
        current = data(client.post(url, json={"raw_text": "新稿", "expected_document_id": first["id"]}))
        expected = current["id"]
    else:
        # 另一窗口只保存摘要，原文 ID 不变。
        current = first
        minutes = data(gen(client, mid))
        fields["expected_revision_no"] = minutes["revision_no"]
        saved = data(client.patch(f"/api/v1/minutes/{minutes['id']}", json={
            "revision_no": minutes["revision_no"], "summary": "甲窗口已核对摘要"}))
        expected = saved["revision_no"]
    if entry in ("meeting_audio", "job"):
        jid = data(upload(client, mid))["id"]
        url = f"{base}/audio/{jid}:confirm" if entry == "meeting_audio" else f"/api/v1/speech/jobs/{jid}:confirm"
        fields["final_text"] = "校对稿"
        args = {"json": fields}
    elif entry == "json":
        fields["raw_text"] = "旧窗口"
        args = {"json": fields}
    else:
        url += "/upload" if entry == "upload" else ""
        args = {"data": fields, "files": {"file": ("记录.txt", "旧窗口".encode())}}
    response = client.post(url, **args)
    err(response, 409, 40901)
    assert response.json()["data"] == {version: expected}
    assert data(client.get(base + "/document")) == current
    if version == "revision_no":
        assert data(client.get(base + "/minutes")) == saved
    if entry in ("meeting_audio", "job"):
        assert data(client.get(f"/api/v1/speech/jobs/{jid}"))["status"] == "pending_review"
    fields["expected_" + version] = expected
    assert data(client.post(url, **args))["version"] == current["version"] + 1


def test_concurrent_replacements_share_a_base_version(client):
    from threading import Barrier

    mid = create(client, "原文")["id"]
    base = f"{BASE}/{mid}"
    original = data(client.get(base + "/document"))
    ready = Barrier(2)

    def replace(text):
        ready.wait(timeout=5)
        return client.post(base + "/documents", json={"raw_text": text, "expected_document_id": original["id"]})

    with ThreadPoolExecutor(2) as pool:
        saved, rejected = sorted(pool.map(replace, ["第一稿", "第二稿"]), key=lambda r: r.status_code)
    current = data(saved)
    err(rejected, 409, 40901)
    assert rejected.json()["data"] == {"document_id": current["id"]}
    assert current["version"] == 2 and data(client.get(base + "/document")) == current


@pytest.mark.parametrize("entry", ["document", "speech", "regenerate"])
@pytest.mark.parametrize("has_saved,expired,status", [(True, True, "saved"), (False, True, "failed"),
                                                       (True, False, "generating")])
def test_minutes_lease_and_revision_agree_across_writes(client, entry, has_saved, expired, status):
    mid = create(client, "初稿")["id"]
    base = f"{BASE}/{mid}"
    doc = data(client.get(base + "/document"))
    saved = data(gen(client, mid)) if has_saved else None
    if entry == "speech":
        jid = data(upload(client, mid))["id"]
        url, fields = f"/api/v1/speech/jobs/{jid}:confirm", {"final_text": "校对稿"}
    elif entry == "document":
        url, fields = base + "/documents", {"raw_text": "新稿"}
    else:
        url, fields = base + "/minutes:generate", {"mode": "regenerate"}
    # 模拟生成进程中断，旧稿仍绑定原文，首次生成则只有目标文档。
    with client.app.state.db.write() as session:
        row = session.get(Minutes, saved["id"]) if saved else Minutes(meeting_id=mid)
        session.add(row)
        row.status, row.generation_attempt_id = "generating", "abandoned"
        row.target_document_id, row.source_content_hash = doc["id"], doc["content_hash"]
        row.base_revision_no = 1 if saved else 0
        row.lease_expires_at = utcnow() + timedelta(minutes=-1 if expired else 5)
    current = data(client.get(base + "/minutes"))
    revision = current["revision_no"]
    assert (current["status"], revision) == (status, 1 if saved else 0)
    fields.update(confirm_overwrite=True, expected_document_id=doc["id"])
    stale = client.post(url, json={**fields, "expected_revision_no": revision + 1})
    err(stale, 409, 40901 if expired else 40902)
    if expired:
        assert stale.json()["data"] == {"revision_no": revision}
    response = client.post(url, json={**fields, "expected_revision_no": revision})
    if not expired:
        err(response, 409, 40902)
        assert data(client.get(base + "/minutes")) == current
        assert data(client.get(base + "/document")) == doc
        return
    result = data(response)
    if entry == "regenerate":
        assert result["revision_no"] == revision + 1
    else:
        assert result["version"] == 2
    with client.app.state.db.read() as session:
        row = session.get(Minutes, current["id"])
        assert row.status == ("saved" if entry == "regenerate" else status)
        assert row.generation_attempt_id is row.lease_expires_at is row.target_document_id is None
        assert row.base_revision_no is row.source_content_hash is None


def test_replace_unsaved_revision_is_zero_and_null_skips_guard(client):
    mid = create(client, "初稿")["id"]
    url = f"{BASE}/{mid}/documents"
    conflict = client.post(url, json={"raw_text": "旧窗口", "expected_revision_no": 1})
    err(conflict, 409, 40901)
    assert conflict.json()["data"] == {"revision_no": 0}
    assert data(client.post(url, json={"raw_text": "更新", "expected_revision_no": 0}))["version"] == 2
    data(gen(client, mid))
    assert data(client.post(url, json={"raw_text": "再更新", "confirm_overwrite": True,
                                      "expected_revision_no": None}))["version"] == 3
    job = data(upload(client, mid))
    assert data(client.post(f"/api/v1/speech/jobs/{job['id']}:confirm", json={
        "final_text": "录音稿", "confirm_overwrite": True, "expected_revision_no": None}))["version"] == 4
