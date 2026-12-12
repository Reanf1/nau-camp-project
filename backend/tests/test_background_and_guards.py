"""长会议后台处理、人工复核和并发写入的接口回归，全部使用临时数据库。"""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier, Event
import time
import wave

from fastapi.testclient import TestClient
import pytest

from app.core.errors import AppError
from app.main import create_app
from app.models.projects import BackgroundTask
from app.services import asr_client, llm_client
from conftest import API, BASE, METADATA, PROJECTS, apply, choice, create, data, err, gen, project, round_of, uid

TASKS = API + "/background-tasks"


def wait_result(client, task):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        detail = data(client.get(f"{TASKS}/{task['id']}"))
        if detail["status"] not in ("queued", "running"):
            return detail
        time.sleep(0.01)
    pytest.fail("后台任务未在测试时限内结束")


def wav_file(frames=100, rate=8000):
    buf = BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, rate, frames, "NONE", ""))
        f.writeframes(bytes(2 * frames))
    return buf.getvalue()


def test_background_minutes_progress_and_allocation(client, config, monkeypatch):
    monkeypatch.setattr(llm_client, "CHUNK_CHARS", 18)
    mid = create(client, "林安：我负责校验仪器。\n周晓：我负责标记线缆。\n贺宁：我负责汇总记录。")["id"]
    base = f"{BASE}/{mid}"
    assert not data(client.get(base))["has_minutes"]
    err(client.post(base + "/allocations:suggest?background=true"), 409, 40903)
    assert data(client.get(TASKS)) == {"tasks": [], "active_count": 0}
    started, release = Event(), Event()
    original = llm_client.mock_extract
    count = 0

    def pause(batch, participants):
        nonlocal count
        count += 1
        if count == 2:
            started.set()
            assert release.wait(5)
        return original(batch, participants)

    monkeypatch.setattr(llm_client, "mock_extract", pause)
    task = data(client.post(base + "/minutes:generate?background=true"))
    try:
        assert task["status"] == "queued" and task["meeting_id"] == mid and started.wait(5)
        assert data(client.get(base))["has_minutes"]
        page = data(client.get(TASKS, params={"limit": 1}))
        (row,) = page["tasks"]
        assert (page["active_count"], row["status"], row["progress_current"]) == (1, "running", 1)
        assert row["progress_total"] >= 2 and row["progress_text"] == f"第 1/{row['progress_total']} 段"
        err(gen(client, mid), 409, 40902)
    finally:
        release.set()
    done = wait_result(client, task)
    assert done["status"] == "succeeded" and done["result"] == data(client.get(base + "/minutes"))
    assert all(done[k].endswith("+00:00") for k in ("created_at", "started_at", "updated_at", "finished_at"))
    cached = data(client.post(base + "/minutes:generate?background=true"))
    assert wait_result(client, cached)["result"] == done["result"]
    suggestion = wait_result(client, data(client.post(base + "/allocations:suggest?background=true")))
    assert suggestion["task_type"] == "allocation_suggest" and len(suggestion["result"]["allocations"]) == 3
    assert len(data(client.get(TASKS, params={"limit": 1}))["tasks"]) == 1


def test_concurrent_sync_and_background_suggestions(client, monkeypatch):
    from app.services import project_llm

    mid, _ = round_of(client, "林安：我负责校验仪器。")
    endpoint = f"{BASE}/{mid}/allocations:suggest"
    original = project_llm.suggest
    started, release = Event(), Event()

    def waiting(*args):
        started.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(project_llm, "suggest", waiting)
    with ThreadPoolExecutor(max_workers=1) as pool:
        sync = pool.submit(client.post, endpoint)
        try:
            assert started.wait(5)
            err(client.post(endpoint, params={"background": True}), 409, 40902)
            assert data(client.get(TASKS))["tasks"] == []
        finally:
            release.set()
        assert data(sync.result())["allocations"]
    started.clear()
    release.clear()
    task = data(client.post(endpoint, params={"background": True}))
    try:
        assert started.wait(5)
        err(client.post(endpoint), 409, 40902)
    finally:
        release.set()
    assert wait_result(client, task)["status"] == "succeeded"


def test_batch_timeout_and_total_budget(client, config, monkeypatch):
    from types import SimpleNamespace
    from app.schemas.llm import SummarySections
    from app.services import llm_client as llm

    # 用可控时钟模拟每段耗时，不在测试中等待真实的 90 秒。
    clock = [0.0]
    monkeypatch.setattr(llm, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    config.llm_timeout_seconds, config.llm_total_timeout_seconds = 90, 210

    def work():
        clock[0] += 75
        return SummarySections()

    progress = []
    with pytest.raises(AppError) as exc:
        llm._call_batches(
            client.app.state.db,
            config,
            None,
            "",
            [("段", work)] * 3,
            SummarySections.model_validate_json,
            "格式无效",
            progress=lambda i, n: progress.append((i, n)),
        )
    assert exc.value.code == 50401 and progress == [(1, 3), (2, 3)]


def test_audio_validation_and_async_retry(client, config, monkeypatch):
    base = f"{BASE}/{data(client.post(BASE, json={'title': '复核', 'input_mode': 'audio', 'meeting_datetime': '2027-05-02T09:30'}))['id']}"
    opts = dict(params={"background": True}, data={"request_id": uid()})
    for ext in ("wav", "mp3", "m4a", "flac", "ogg", "aac", "webm"):
        bad = wav_file()[:-10] if ext == "wav" else b"this is a text document"
        err(client.post(base + "/audio", files={"file": ("x." + ext, bad)}, **opts), 422, 42200)
    for blob in (b"text\x00bytes", b"%PDF-1.7", b"PK\x03\x04abc"):
        err(client.post(BASE + "/parse-document", files={"file": ("x.txt", blob)}), 422, 42200)
    assert data(client.get(TASKS))["tasks"] == data(client.get(base + "/audio/jobs")) == []
    assert (config.max_audio_upload_mb, config.max_audio_duration_seconds, config.asr_timeout_seconds) == (
        100,
        3600,
        600,
    )
    with monkeypatch.context() as m:

        def fail(*args):
            raise AppError(502, 50202, "暂时无法转写")

        m.setattr(asr_client, "transcribe", fail)
        task = data(client.post(base + "/audio", files={"file": ("x.wav", wav_file())}, **opts))
        error = wait_result(client, task)
        assert error["status"] == "failed" and error["error_message"] == "暂时无法转写"
    replay = data(client.post(base + "/audio", files={"file": ("x.wav", wav_file())}, **opts))
    assert replay["id"] == task["id"] and replay["speech_job_id"] == task["speech_job_id"]
    retry = data(client.post(f"{API}/speech/jobs/{task['speech_job_id']}:transcribe?background=true"))
    assert wait_result(client, retry)["result"]["status"] == "pending_review"
    err(client.post(base + "/minutes:generate?background=true"), 409, 40905)


@pytest.mark.parametrize("bind_to", ["new_meeting", "existing_document"])
def test_draft_audio_queue_links_all_attempts_to_meeting(client, bind_to):
    def upload(endpoint):
        return data(client.post(endpoint, params={"background": True}, data={"request_id": uid()},
                                files={"file": ("录音.wav", wav_file())}))

    draft = upload(API + "/speech/transcribe")
    job_id = draft["speech_job_id"]
    finished = wait_result(client, draft)
    assert finished["meeting_id"] is None and finished["title"] == "录音转写 · 录音.wav"
    # 同一份录音可以有多次任务记录，其他草稿即使用同一文件名也不能被认领。
    second = data(client.post(f"{API}/speech/jobs/{job_id}:transcribe?background=true"))
    other = upload(API + "/speech/transcribe")
    wait_result(client, other)
    title = "仪器复核交接"
    body = {"raw_text": finished["result"]["raw_text"], "speech_job_id": job_id}
    if bind_to == "new_meeting":
        mid = data(client.post(BASE, json={**METADATA, "title": title, **body}))["id"]
    else:
        mid = create(client, "仪器已校准。", title=title)["id"]
        data(client.post(f"{BASE}/{mid}/documents", json=body))
    job = data(client.get(f"{API}/speech/jobs/{job_id}"))
    assert (job["meeting_id"], job["status"]) == (mid, "confirmed")
    with client.app.state.db.read() as session:
        assert all(session.get(BackgroundTask, t["id"]).meeting_id == mid for t in (draft, second))

    direct = upload(f"{BASE}/{mid}/audio")
    assert (direct["meeting_id"], direct["title"]) == (mid, "录音转写 · " + title)
    wait_result(client, direct)
    # 模拟升级前已认领但任务外键为空的数据，读取列表与详情也应立即获得有效目标。
    with client.app.state.db.write() as session:
        session.get(BackgroundTask, second["id"]).meeting_id = None
    data(client.patch(f"{BASE}/{mid}", json={"title": title + "复盘"}))
    rows = {t["id"]: t for t in data(client.get(TASKS))["tasks"]}
    for task in (draft, second, direct):
        detail = data(client.get(f"{TASKS}/{task['id']}"))
        for view in (rows[task["id"]], detail):
            assert (view["meeting_id"], view["title"]) == (mid, "录音转写 · 仪器复核交接复盘")
    assert rows[other["id"]]["meeting_id"] is None and rows[other["id"]]["title"] == other["title"]


def test_container_headers_and_long_recording(client):
    from app.services.audio_file import check_audio

    # 各容器的首块单独校验，避免资源文件和外部解码器依赖。
    prefixes = {
        "mp3": b"ID3\x04\0\0\0\0\0\0" + b"\xff\xfb\x90\x00" + bytes(413),
        "m4a": b"\0\0\0\x10ftypM4A " + bytes(4),
        "flac": b"fLaC\x80\0\0\x22" + bytes(34) + b"\xff\xf8",
        "ogg": b"OggS" + bytes(22) + b"\x01\x08OpusHead",
        "aac": b"\xff\xf1\x50\x80\x01\x1f\xfc\0",
        "webm": b"\x1a\x45\xdf\xa3\x87\x42\x82\x84webm\x18\x53\x80\x67",
    }
    for ext, blob in prefixes.items():
        check_audio(BytesIO(blob), ext, len(blob), 3600)
        with pytest.raises(AppError) as exc:
            check_audio(BytesIO(blob[:6]), ext, 6, 3600)
        assert exc.value.code == 42200
    # 低采样率的合成 WAV 可以精确覆盖整小时边界，不写入超大夹具。
    endpoint = API + "/speech/transcribe"
    for seconds in (3600, 3601):
        blob = wav_file(frames=seconds * 10, rate=10)
        response = client.post(
            endpoint, files={"file": ("长会.wav", blob)}, data={"request_id": uid()}, params={"background": True}
        )
        if seconds == 3600:
            assert wait_result(client, data(response))["result"]["status"] == "pending_review"
        else:
            err(response, 413, 41300)


def test_restart_releases_queued_minutes_and_running_speech(config, monkeypatch):
    with TestClient(create_app(config)) as first:
        monkeypatch.setattr(first.app.state.queue, "dispatch", lambda task, work: task)
        mid = create(first, "周晓：我负责整理库存。")["id"]
        pending = data(first.post(f"{BASE}/{mid}/minutes:generate?background=true"))
        audio = data(
            first.post(
                API + "/speech/transcribe?background=true",
                data={"request_id": uid()},
                files={"file": ("草稿.wav", wav_file())},
            )
        )
        with first.app.state.db.write() as s:
            s.get(BackgroundTask, audio["id"]).status = "running"
        assert data(first.get(TASKS, params={"limit": 1}))["active_count"] == 2
    with TestClient(create_app(config)) as client:
        for task in (pending, audio):
            detail = wait_result(client, task)
            assert detail["status"] == "failed" and detail["error_message"] == "服务已重启，任务已中断，请重新发起"
        assert not data(client.get(f"{BASE}/{mid}"))["has_minutes"]
        assert data(gen(client, mid))["status"] == "saved"
        assert (
            data(client.post(f"{API}/speech/jobs/{audio['speech_job_id']}:transcribe"))["status"]
            == "pending_review"
        )


def test_stale_contributions_keep_withdraw_and_resync(client):
    pid = project(client)
    project_url = f"{PROJECTS}/{pid}"
    a, minutes = round_of(client, "林安：我负责校验仪器。\n周晓：我负责标记线缆。\n贺宁：会议决定采用轮班制度。")
    first, second = [i["id"] for i in minutes["action_items"]]
    (decision,) = minutes["conclusions"]
    apply(
        client,
        a,
        choice(first, pid, "create_task"),
        choice(second, pid, "create_task"),
        choice(decision["id"], pid, "create_conclusion"),
    )
    tid, deleted = [r["id"] for r in data(client.get(project_url + "/tasks"))]
    b, newer = round_of(client, "林安：会议决定采用校验结果。")
    apply(client, b, choice(newer["conclusions"][0]["id"], pid, "update_task", target=tid, status="done"))
    base = f"{BASE}/{a}"
    data(
        client.post(base + "/documents", json={"raw_text": "林安：我负责校验传感器。", "confirm_overwrite": True})
    )
    updated = data(gen(client, a, mode="regenerate", confirm_overwrite=True))
    details = data(client.get(project_url))
    stale = data(client.get(base + "/allocations"))["stale_items"]
    assert stale == details["stale_items"] and len(stale) == 3
    for entry in stale:
        assert entry["action_kind"] == "created" and entry["source_meeting_id"] == a
        decision = "keep" if entry["entity_type"] == "conclusion" else "withdraw"
        response = data(
            client.post(
                project_url + "/stale-items:resolve",
                json=dict(
                    entity_type=entry["entity_type"],
                    expected_event_ids=entry["event_ids"],
                    entity_id=entry["entity_id"],
                    source_meeting_id=a,
                    decision=decision,
                ),
            )
        )
    assert not response["stale_items"] and any(m["id"] == a and m["needs_resync"] for m in response["meetings"])
    apply(client, a, dict(minutes_item_id=updated["action_items"][0]["id"], decision="unassign"))
    assert not any(m["needs_resync"] for m in data(client.get(project_url))["meetings"])
    assert [(t["id"], t["status"]) for t in data(client.get(project_url + "/tasks"))] == [(tid, "done")]
    assert len(data(client.get(project_url + "/conclusions"))) == 1
    # B 会议当时仅推进既有任务，失源后应标为 updated，并支持单独撤回。
    data(
        client.post(f"{BASE}/{b}/documents", json={"raw_text": "林安：记录下次议题。", "confirm_overwrite": True})
    )
    data(gen(client, b, mode="regenerate", confirm_overwrite=True))
    (update,) = data(client.get(f"{BASE}/{b}/allocations"))["stale_items"]
    assert (update["action_kind"], update["entity_id"], update["source_meeting_id"]) == ("updated", tid, b)
    data(
        client.post(
            project_url + "/stale-items:resolve",
            json=dict(entity_type="task", entity_id=tid, source_meeting_id=b, decision="withdraw",
                      expected_event_ids=update["event_ids"]),
        )
    )
    assert data(client.get(project_url + "/tasks")) == []
    history = data(client.get(project_url + "/history"))
    assert {e["action"] for e in history if e["meeting_id"] == a and e["source_kind"] == "manual"} == {
        "keep_stale_item",
        "withdraw_stale_item",
    }
    assert any(
        e["target_id"] == deleted and e["after_snapshot"]["deleted"]
        for e in history
        if e["action"] == "withdraw_stale_item"
    )


def test_date_warnings_preserve_original_deadlines(client):
    mid, minutes = round_of(
        client,
        "林安：我负责明天下午三点前提交报告。\n周晓：我负责下周三提交清单。\n贺宁：我负责12月15日提交说明。\n顾朗：我负责3天内汇总回执。",
    )
    base, url = f"{BASE}/{mid}", f"{API}/minutes/{minutes['id']}"
    original = minutes["action_items"]
    data(client.patch(base, json={"meeting_date": "2026-12-01"}))
    same_week = data(client.get(base + "/minutes"))["date_change_warnings"]
    assert any(w["suggested_due_display"] == w["current_due_display"] for w in same_week)
    data(client.patch(base, json={"meeting_date": "2026-12-08"}))
    saved = data(client.get(base + "/minutes"))
    warnings = saved["date_change_warnings"]
    assert len(warnings) == 3 and {w["suggested_due_display"] for w in warnings} == {
        "2026-12-09 15:00",
        "2026-12-16",
        "2026-12-11",
    }
    assert saved["action_items"] == original and minutes["date_change_warnings"] == []
    saved = data(gen(client, mid, mode="regenerate", scope="summary", confirm_overwrite=True))
    assert saved["date_change_warnings"] == warnings and saved["action_items"] == original
    edited = data(
        client.patch(
            url,
            json={"revision_no": saved["revision_no"], "items": [{"id": warnings[0]["item_id"], "confirm": True}]},
        )
    )
    assert edited["date_change_warnings"] == warnings[1:]
    assert not data(client.post(base + "/minutes:dismiss-date-warnings"))["date_change_warnings"]
    data(client.patch(base, json={"meeting_date": "2026-12-15"}))
    summary = data(gen(client, mid, mode="regenerate", regenerate_scope="summary", confirm_overwrite=True))
    assert summary["date_change_warnings"] and summary["action_items"] == edited["action_items"]
    assert not data(gen(client, mid, mode="regenerate", scope="items", confirm_overwrite=True))["date_change_warnings"]
    data(client.patch(base, json={"meeting_date": "2026-12-22"}))
    assert data(client.get(base + "/minutes"))["date_change_warnings"]
    assert not data(gen(client, mid, mode="regenerate", confirm_overwrite=True))["date_change_warnings"]


def test_project_edit_checks_task_and_conclusion_revisions(client):
    pid = project(client)
    for group, field in (("tasks", "title"), ("conclusions", "content")):
        coll = f"{PROJECTS}/{pid}/{group}"
        row = data(client.post(coll, json={field: "初始"}))
        endpoint = coll + f"/{row['id']}"
        patch = {"expected_revision": row["revision_no"], field: "已修改"}
        assert data(client.patch(endpoint, json=patch))["revision_no"] == row["revision_no"] + 1
        err(client.patch(endpoint, json=patch), 409, 40901)
        latest = data(client.patch(endpoint, json={field: "再次修改"}))
        assert latest[field] == "再次修改"
        data(client.delete(endpoint))
        err(client.patch(endpoint, json={field: "并发修改", "expected_revision":latest["revision_no"]}), 409, 40901)


@pytest.mark.parametrize("background", [False, True])
@pytest.mark.parametrize("scope", ["ensure", "all", "summary", "items"])
def test_stale_generation_does_not_claim_or_enqueue(client, background, scope):
    mid, old = round_of(client)
    base = f"{BASE}/{mid}"
    doc = data(client.post(base + "/documents", json={"raw_text": "林安：我负责校验。", "confirm_overwrite": True}))
    saved = data(client.patch(f"{API}/minutes/{old['id']}", json={"revision_no": 1, "summary": "已编辑"}))
    args = {} if scope == "ensure" else dict(mode="regenerate", scope=scope, confirm_overwrite=True)
    for key, stale, expected in [("document_id", old["document_id"], doc["id"]), ("revision_no", 1, 2)]:
        body = dict(args, expected_document_id=doc["id"], expected_revision_no=saved["revision_no"])
        body["expected_" + key] = stale
        res = client.post(base + "/minutes:generate", params={"background": background}, json=body)
        err(res, 409, 40901)
        assert res.json()["data"] == {key: expected}
    assert data(client.get(TASKS))["tasks"] == []
    assert data(client.get(base + "/minutes")) == saved


@pytest.mark.parametrize("second", [{"participants": ["林安", "周晓", "吴彦"]}, {"participants": ["林安"]},
                                    {"title": "新标题"}])
def test_concurrent_meeting_edits_check_only_supplied_originals(client, second):
    meeting = create(client, "例会", participants=["林安", "周晓"])
    url = f"{BASE}/{meeting['id']}"
    ready = Barrier(2)

    def edit(change):
        original = {"expected_" + key: meeting[key] for key in change}
        ready.wait(timeout=5)
        return client.patch(url, json={**change, **original})

    first = {"participants": [*meeting["participants"], "李敏"]}
    with ThreadPoolExecutor(2) as pool:
        responses = sorted(pool.map(edit, [first, second]), key=lambda r: r.status_code)
    saved = data(responses[0])
    current = data(client.get(url))
    if "title" in second:
        data(responses[1])
        assert current["title"] == second["title"] and current["participants"] == first["participants"]
    else:
        err(responses[1], 409, 40901)
        assert responses[1].json()["message"] == "会议信息已更新，请核对最新内容后再保存"
        assert responses[1].json()["data"] == {"meeting": saved} and current == saved
        assert len(data(client.get(url + "/audit-logs"))) == 1


def test_meeting_edit_normalizes_and_checks_all_originals_atomically(client):
    mid, minutes = round_of(client)
    url = f"{BASE}/{mid}"
    before = data(client.get(url))
    people = before["participants"]
    saved = data(client.patch(url, json={
        "meeting_datetime": "2026-12-02T09:30", "title": "改期",
        "expected_title": f"  {before['title']} ", "expected_participants": [" ", *people, people[0]],
        "expected_meeting_date": before["meeting_date"], "expected_meeting_hour": before["meeting_hour"],
    }))
    current = data(client.get(url + "/minutes"))
    assert current["revision_no"] == minutes["revision_no"] + 1
    history = data(client.get(url + "/audit-logs"))
    for field in ("title", "meeting_date", "meeting_hour", "participants"):
        stale = [] if field == "participants" else before[field]
        res = client.patch(url, json={"expected_" + field: stale, "title": "不应生效", "participants": []})
        err(res, 409, 40901)
        assert res.json()["data"] == {"meeting": saved}
    assert data(client.get(url)) == saved and data(client.get(url + "/minutes")) == current
    assert data(client.get(url + "/audit-logs")) == history
    assert data(client.patch(url, json={"participants": [], "expected_participants": None}))["participants"] == []


def test_noop_item_edits_keep_warning_and_confirmation(client):
    mid, saved = round_of(client, "林安：我负责明天下午三点前提交报告。")
    base = f"{BASE}/{mid}"
    data(client.patch(base, json={"meeting_date": "2026-12-08"}))
    current = data(client.get(base + "/minutes"))
    item, = saved["action_items"]
    warnings = current["date_change_warnings"]
    revision = current["revision_no"]
    assert warnings and item["confirmation_source"] == "ai_confirmed"
    full = {k: item[k] for k in ("item_type", "content", "owner", "owner_status", "due_date", "due_date_raw",
                                "due_date_status", "due_time_display", "status", "source_refs")}
    for patch in ({}, {"confirm": False}, {"content": "  " + item["content"]}, {"due_date": item["due_date"]}, full):
        current = data(client.patch(f"{API}/minutes/{saved['id']}", json={
            "revision_no": current["revision_no"], "items": [{"id": item["id"], **patch}]}))
        assert current["action_items"] == [item]
        assert current["revision_no"] == revision
        assert current["date_change_warnings"] == warnings
        assert not current["summary_needs_regenerate"]
    confirmed = data(client.patch(f"{API}/minutes/{saved['id']}", json={
        "revision_no": current["revision_no"],
        "items": [{"id": item["id"], "confirmation_source": "manual_confirmed"}]}))
    assert not confirmed["date_change_warnings"] and confirmed["action_items"][0]["is_manually_edited"]


def test_explicit_confirmation_completes_manual_edit_then_clears_only_its_warning(client):
    mid, first = round_of(client, "林安：我负责明天下午三点前提交报告。\n陈晗：我负责后天整理资料。")
    base = f"{BASE}/{mid}"
    task, other = first["action_items"]

    def patch(minutes, **fields):
        return data(client.patch(f"{API}/minutes/{first['id']}", json={
            "revision_no": minutes["revision_no"], "items": [{"id": task["id"], **fields}]}))

    edited = patch(first, content="提交复核报告")
    card = edited["action_items"][0]
    assert (card["confirmation_source"], card["confidence"], card["evidence_status"]) == (
        "manual_confirmed", 94, "manual")
    assert patch(edited, confirmation_source="manual_confirmed") == edited
    confirmed = patch(edited, confirm=True)
    card = confirmed["action_items"][0]
    assert confirmed["revision_no"] == edited["revision_no"] + 1
    assert card["confidence"] == 100 and card["evidence_status"] == "verified" and card["review_hint"] is None
    assert patch(confirmed, confirm=True) == confirmed

    data(client.patch(base, json={"meeting_date": "2026-12-07"}))
    current = data(client.get(base + "/minutes"))
    assert {w["item_id"] for w in current["date_change_warnings"]} == {task["id"], other["id"]}
    for fields in ({}, {"confirm": False}, {"content": card["content"]}):
        assert patch(current, **fields) == current
    history = data(client.get(base + "/audit-logs"))
    reviewed = patch(current, confirm=True)
    assert reviewed["revision_no"] == current["revision_no"] + 1
    assert [w["item_id"] for w in reviewed["date_change_warnings"]] == [other["id"]]
    assert patch(reviewed, confirm=True) == reviewed
    assert len(data(client.get(base + "/audit-logs"))) == len(history) + 1


def test_confirmation_uses_submitted_references_and_clears_review_hint(client):
    _, minutes = round_of(client, "林安：需要整理材料。")
    item, = minutes["action_items"]
    assert item["review_hint"] and item["source_refs"]
    url = f"{API}/minutes/{minutes['id']}"
    for refs, state in (([], "manual"), (item["source_refs"], "verified")):
        patch = {"id": item["id"], "source_refs": refs, "confirm": True}
        minutes = data(client.patch(url, json={"revision_no": minutes["revision_no"], "items": [patch]}))
        confirmed, = minutes["action_items"]
        assert confirmed["evidence_status"] == state and confirmed["review_hint"] is None
        assert data(client.patch(url, json={"revision_no": minutes["revision_no"], "items": [patch]})) == minutes


@pytest.mark.parametrize("legacy", [{"due_date": "2027-05-10"}, {"due_date": None},
                                     {"due_date_status": "unmentioned"}, {"due_date_raw": "下周五"}])
def test_display_deadline_takes_precedence_before_change_detection(client, legacy):
    mid, saved = round_of(client, "林安：我负责明天下午三点前提交报告。")
    item, = saved["action_items"]
    assert item["due_time_display"] == "2026-12-01 15:00" and item["due_date_raw"] == "明天下午三点前"
    url = f"{API}/minutes/{saved['id']}"
    data(client.patch(f"{BASE}/{mid}", json={"meeting_date": "2026-12-07"}))
    current = data(client.get(f"{BASE}/{mid}/minutes"))
    assert current["date_change_warnings"]
    patch = {"id": item["id"], "due_time_display": item["due_time_display"], **legacy}
    body = {"revision_no": current["revision_no"], "items": [patch]}
    assert data(client.patch(url, json=body)) == current
    patch["due_time_display"] = "后天"
    changed = data(client.patch(url, json=body))
    updated, = changed["action_items"]
    assert (updated["due_time_display"], updated["due_date_raw"], updated["due_date"], updated["due_date_status"]) == (
        "后天", "后天", "2026-12-09", "explicit")
    assert not changed["date_change_warnings"]


def test_list_queries_are_batched(client, decision_topic):
    from sqlalchemy import event

    pid = project(client)
    mid, _ = round_of(client, pid=pid)
    job = data(client.post(f"{BASE}/{mid}/audio", data={"request_id": uid()},
                           files={"file": ("记录.wav", wav_file())}))
    data(client.post(decision_topic + "/decisions", json={"request_id": uid(), "question_text": "综合判断"}))
    topics = API + "/topics"
    for i in range(49):
        create(client, "原文")
        data(client.post(topics, json={"title": str(i)}))

    def fetch(url, limit):
        statements = []

        def count(conn, cursor, sql, *args):
            if sql.lstrip().upper().startswith("SELECT"):
                statements.append(sql)

        engine = client.app.state.db.engine
        event.listen(engine, "before_cursor_execute", count)
        try:
            rows = data(client.get(url))
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert len(rows) == 50 and 0 < len(statements) <= limit
        return rows

    meetings = fetch(BASE, 6)
    assert meetings[-1] == data(client.get(f"{BASE}/{mid}"))
    assert meetings[-1]["latest_speech_job_status"] == job["status"] and meetings[-1]["has_minutes"]
    assert meetings[-1]["projects"][0]["id"] == pid and not meetings[0]["has_minutes"]
    rows = fetch(topics, 4)
    assert rows[-1] == data(client.get(decision_topic))
    assert rows[-1]["active_material_count"] == 3 and rows[-1]["latest_analysis_at"]
    assert rows[0]["active_material_count"] == 0 and rows[0]["latest_analysis_at"] is None
