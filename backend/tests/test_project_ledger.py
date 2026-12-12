"""通过真实 HTTP 契约核对会议时间轴、直接归属、人工修改与逐项撤回。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
from threading import Barrier

from docx import Document
from openpyxl import load_workbook
import pytest

from sqlalchemy import select
from app.models import IdempotencyRecord
from app.models.projects import MeetingDraftProject, MeetingItemAllocation
from app.schemas.api import utc_iso
from conftest import API, BASE, FIRST, PROJECTS, apply, choice, cloud, confirm_body, create, data, err, gen, project, round_of, uid


def progress(c, mid, pid=None):
    return data(c.get(f"{BASE}/{mid}/project-progress", params={} if pid is None else {"project_id": pid}))


def card(minutes, kind):
    return minutes["action_items" if kind == "task" else "conclusions"][0]["id"]


@pytest.mark.parametrize("decision", ["keep", "withdraw"])
@pytest.mark.parametrize("kind,change", [("task", {"confirmation_source": "unconfirmed"}),
                                         ("conclusion", {"item_type": "question"})])
def test_demoted_card_requires_review_before_reallocation(client, kind, change, decision):
    pid = project(client)
    mid, minutes = round_of(client)
    project_url, base = f"{PROJECTS}/{pid}", f"{BASE}/{mid}"
    url = f"{API}/minutes/{minutes['id']}"
    group = "action_items" if kind == "task" else "conclusions"
    iid = card(minutes, kind)
    allocation = choice(iid, pid, "create_" + kind)
    assigned = apply(client, mid, allocation)
    assert data(client.get(base + "/minutes"))[group][0]["project_sync"]["project_id"] == pid
    targets = project_url + "/" + kind + "s"
    original, = data(client.get(targets))

    pending = data(client.patch(url, json={"revision_no": minutes["revision_no"], "items": [{"id": iid, **change}]}))
    item, = pending["pending_items"]
    assert item["id"] == iid and item["confirmation_source"] == "unconfirmed" and item["project_sync"] is None
    review = data(client.get(base + "/allocations"))
    assert review["allocation_revision"] == assigned["allocation_revision"] + 1
    assert all(r["minutes_item_id"] != iid for r in review["allocations"])
    stale, = review["stale_items"]
    assert (stale["entity_type"], stale["entity_id"]) == (kind, original["id"])
    assert data(client.get(project_url))["stale_items"] == [stale]
    assert data(client.get(targets)) == [original]
    resolved = data(client.post(project_url + "/stale-items:resolve", json={
        "expected_event_ids": stale["event_ids"],
        "entity_type": kind, "entity_id": original["id"], "source_meeting_id": mid, "decision": decision}))
    assert not resolved["stale_items"]
    assert data(client.get(targets)) == ([original] if decision == "keep" else [])

    # 保留旧贡献也不代表转正的卡片已经重新归属。
    restored = data(client.patch(url, json={"revision_no": pending["revision_no"], "items": [{"id": iid, "confirm": True}]}))
    assert restored[group][0]["project_sync"] is None
    current = data(client.get(base + "/allocations"))
    assert next(r for r in current["allocations"] if r["minutes_item_id"] == iid)["status"] == "unassigned"
    assert not apply(client, mid, allocation)["stale_items"]
    assert data(client.get(base + "/minutes"))[group][0]["project_sync"]["project_id"] == pid
    assert len(data(client.get(targets))) == 1


def edit_card(client, minutes, iid, **fields):
    return data(client.patch(f"{API}/minutes/{minutes['id']}", json={
        "revision_no": minutes["revision_no"], "items": [{"id": iid, **fields}]}))


@pytest.mark.parametrize("kind", ["task", "conclusion"])
@pytest.mark.parametrize("decision", ["keep", "withdraw"])
@pytest.mark.parametrize("change", ["replace", "expand"])
def test_stale_resolution_checks_whole_group(client, kind, decision, change):
    pid = project(client)
    url = f"{PROJECTS}/{pid}"
    mid, minutes = round_of(client, FIRST + "\n林安：我负责发通知。\n李晴：会议决定采用线上通知。")
    first, second = [i["id"] for i in minutes["action_items" if kind == "task" else "conclusions"]]
    create_target = choice(first, pid, "create_" + kind)
    apply(client, mid, create_target)
    target, = data(client.get(url + "/" + kind + "s"))
    if change == "expand":
        apply(client, mid, choice(second, pid, "update_" + kind, target=target["id"]))
    minutes = edit_card(client, minutes, first, confirmation_source="unconfirmed")
    old, = data(client.get(url))["stale_items"]
    body = dict(entity_type=kind, entity_id=target["id"], source_meeting_id=mid, decision=decision)
    err(client.post(url + "/stale-items:resolve", json=body), 409, 40903)
    if change == "replace":
        minutes = edit_card(client, minutes, first, content="修订稿", confirm=True)
        apply(client, mid, create_target)
        second = first
    edit_card(client, minutes, second, confirmation_source="unconfirmed")
    current = data(client.get(url))
    new, = current["stale_items"]
    assert (old["id"] == new["id"]) == (change == "expand")
    assert len(new["event_ids"]) == (2 if change == "expand" else 1)
    body["expected_event_ids"] = old["event_ids"]
    err(client.post(url + "/stale-items:resolve", json=body), 409, 40903)
    assert data(client.get(url)) == current
    body["expected_event_ids"] = new["event_ids"][::-1]
    assert not data(client.post(url + "/stale-items:resolve", json=body))["stale_items"]
    assert bool(data(client.get(url + "/" + kind + "s"))) == (decision == "keep")


@pytest.mark.parametrize("kind", ["task", "conclusion"])
@pytest.mark.parametrize("keep", [False, True])
def test_reassigned_create_uses_current_card_and_preserves_later_meeting(client, kind, keep):
    pid = project(client)
    url = f"{PROJECTS}/{pid}"
    targets = url + "/" + kind + "s"
    mid, minutes = round_of(client)
    iid = card(minutes, kind)
    old = dict(title="旧标题", owner="旧负责人", due_date="2026-12-01") if kind == "task" else dict(content="旧结论")
    apply(client, mid, choice(iid, pid, "create_" + kind, **old))
    original, = data(client.get(targets))
    later, other = round_of(client)
    patch = dict(status="done", progress_note="后续进展") if kind == "task" else dict(note="后续进展")
    apply(client, later, choice(card(other, kind), pid, "update_" + kind, target=original["id"], **patch))
    minutes = edit_card(client, minutes, iid, confirmation_source="unconfirmed")
    if keep:
        group, = data(client.get(url))["stale_items"]
        data(client.post(url + "/stale-items:resolve", json=dict(
            entity_type=kind, entity_id=original["id"], source_meeting_id=mid,
            expected_event_ids=group["event_ids"], decision="keep")))
    edit_card(client, minutes, iid, content="新正文", confirm=True)
    request = choice(iid, pid, "create_" + kind)
    request[kind + "_payload"] = {}
    saved = apply(client, mid, request)
    assert not saved["stale_items"]
    target, = data(client.get(targets))
    assert target["id"] == original["id"] and target["last_source_meeting_id"] == later
    assert target["title" if kind == "task" else "content"] == "新正文"
    assert patch.items() <= target.items()
    if kind == "task":
        assert target["owner"] == minutes["pending_items"][0]["owner"] and target["due_date"] is None
    # 更新动作空载荷仅再次确认出处，不能被本次卡片默认字段覆盖。
    apply(client, mid, choice(iid, pid, "update_" + kind, target=target["id"]))
    again, = data(client.get(targets))
    assert patch.items() <= again.items() and again["title" if kind == "task" else "content"] == "新正文"


@pytest.mark.parametrize("kind", ["task", "conclusion"])
@pytest.mark.parametrize("decision", ["keep", "withdraw"])
def test_switch_formal_type_requires_review(client, kind, decision):
    pid = project(client)
    mid, minutes = round_of(client)
    iid = card(minutes, kind)
    apply(client, mid, choice(iid, pid, "create_" + kind))
    group, new_type = ("conclusions", "conclusion") if kind == "task" else ("action_items", "action_item")
    minutes = edit_card(client, minutes, iid, item_type=new_type)
    assert next(i for i in minutes[group] if i["id"] == iid)["project_sync"] is None
    result = data(client.get(f"{BASE}/{mid}/allocations"))
    row = next(i for i in result["allocations"] if i["minutes_item_id"] == iid)
    assert row["status"] == "unassigned" and row["target_action"] is None
    stale, = result["stale_items"]
    target, = data(client.get(f"{PROJECTS}/{pid}/{kind}s"))
    assert (stale["entity_type"], stale["entity_id"]) == (kind, target["id"])
    # 可以先确认新归属，也可以先保留旧贡献。两种顺序都不能隐式删除旧目标。
    body = dict(entity_type=kind, entity_id=target["id"], source_meeting_id=mid, decision=decision,
                expected_event_ids=stale["event_ids"])
    resolve = f"{PROJECTS}/{pid}/stale-items:resolve"
    if decision == "keep":
        data(client.post(resolve, json=body))
    new_kind = "conclusion" if kind == "task" else "task"
    assigned = apply(client, mid, choice(iid, pid, "create_" + new_kind))
    assert data(client.get(f"{PROJECTS}/{pid}/{kind}s")) == [target]
    if decision == "withdraw":
        assert assigned["stale_items"] == [stale]
        data(client.post(resolve, json=body))
        assert not data(client.get(f"{PROJECTS}/{pid}/{kind}s"))
    assert not data(client.get(f"{PROJECTS}/{pid}"))["stale_items"]
    assert len(data(client.get(f"{PROJECTS}/{pid}/{new_kind}s"))) == 1


@pytest.mark.parametrize("decision", ["keep", "withdraw"])
def test_only_changed_sources_need_resync(client, decision):
    pid = project(client)
    mid, minutes = round_of(client)
    base, url = f"{BASE}/{mid}", f"{PROJECTS}/{pid}"
    first, second = card(minutes, "task"), card(minutes, "conclusion")
    task, fact = choice(first, pid, "create_task"), choice(second, pid, "create_conclusion")
    original = apply(client, mid, task, fact)
    times = {r["minutes_item_id"]: r["confirmed_at"] for r in original["allocations"]}
    minutes = edit_card(client, minutes, first, confirmation_source="unconfirmed")
    group, = data(client.get(url))["stale_items"]
    detail = data(client.post(url + "/stale-items:resolve", json=dict(
        entity_type="task", entity_id=group["entity_id"], source_meeting_id=mid,
        expected_event_ids=group["event_ids"], decision=decision)))
    assert not detail["meetings"][0]["needs_resync"]
    minutes = edit_card(client, minutes, first, confirm=True)
    apply(client, mid, task)
    minutes = edit_card(client, minutes, second, confirm=True)
    data(client.patch(base, json={"title": "只改抬头"}))
    minutes = data(gen(client, mid, mode="regenerate", confirm_overwrite=True, regenerate_scope="summary"))
    assert not data(client.get(url))["meetings"][0]["needs_resync"]
    minutes = edit_card(client, minutes, second, content="确有变化")
    edit_card(client, minutes, first, owner="新负责人")
    result = apply(client, mid, task)
    assert data(client.get(url))["meetings"][0]["needs_resync"]
    remaining, = [r for r in result["allocations"] if r["needs_resync"]]
    assert remaining["minutes_item_id"] == second and remaining["confirmed_at"] == times[second]
    apply(client, mid, choice(second, pid, "create_conclusion", content="确有变化"))
    assert not data(client.get(url))["meetings"][0]["needs_resync"]


def test_old_allocation_replay_cannot_resolve_current_group(client):
    pid = project(client)
    mid, minutes = round_of(client)
    iid = card(minutes, "task")
    apply(client, mid, choice(iid, pid, "create_task"))
    edit_card(client, minutes, iid, confirmation_source="unconfirmed")
    url = f"{BASE}/{mid}/allocations:confirm"
    body = confirm_body(client, mid, choice(card(minutes, "conclusion"), pid, "create_conclusion"))
    saved = data(client.post(url, json=body))
    # 模拟升级前没有逐行同步标志和事件集合的幂等快照。
    saved["allocations"][0].pop("needs_resync")
    saved["stale_items"][0].pop("event_ids")
    with client.app.state.db.write() as session:
        record = session.scalar(select(IdempotencyRecord).filter_by(request_id=body["request_id"]))
        record.response_body_json = saved
    replay = data(client.post(url, json=body))
    stale, = replay["stale_items"]
    assert stale["event_ids"] == [] and not replay["allocations"][0]["needs_resync"]
    err(client.post(f"{PROJECTS}/{pid}/stale-items:resolve", json=dict(
        entity_type="task", entity_id=stale["entity_id"], source_meeting_id=mid,
        expected_event_ids=stale["event_ids"], decision="withdraw")), 409, 40903)


def test_suggest_after_reconfirming_does_not_discard_unresolved_contribution(client):
    pid = project(client)
    mid, minutes = round_of(client, "陈晨：我负责整理名单。")
    iid = card(minutes, "task")
    apply(client, mid, choice(iid, pid, "create_task"))
    for change in ({"confirmation_source": "unconfirmed"}, {"confirm": True}):
        minutes = data(client.patch(f"{API}/minutes/{minutes['id']}", json={
            "revision_no": minutes["revision_no"], "items": [{"id": iid, **change}]}))
    url = f"{BASE}/{mid}/allocations"
    stale, = data(client.get(url))["stale_items"]
    suggested = data(client.post(url + ":suggest"))
    assert suggested["stale_items"] == [stale] and suggested["allocations"][0]["suggestion"]
    assert data(client.get(url))["stale_items"] == [stale]
    data(client.post(f"{PROJECTS}/{pid}/stale-items:resolve", json={
        "expected_event_ids": stale["event_ids"],
        "entity_type": "task", "entity_id": stale["entity_id"], "source_meeting_id": mid, "decision": "withdraw"}))
    assert not data(client.get(f"{PROJECTS}/{pid}/tasks"))


def test_delete_origin_meeting_preserves_target_names_and_progress(client):
    pid = project(client)
    base = f"{PROJECTS}/{pid}"
    first, m1 = round_of(client)
    apply(client, first, choice(card(m1, "task"), pid, "create_task", title="编制交付清单"),
          choice(card(m1, "conclusion"), pid, "create_conclusion", content="采用分批验收"))
    task, = data(client.get(base + "/tasks"))
    conclusion, = data(client.get(base + "/conclusions"))
    second, m2 = round_of(client, "林安：我负责提交签收回执。\n赵宁：会议决定按原计划执行。")
    apply(client, second, choice(card(m2, "task"), pid, "update_task", target=task["id"], status="done"),
          choice(card(m2, "conclusion"), pid, "update_conclusion", target=conclusion["id"], note="已收到回执"))
    data(client.delete(f"{BASE}/{first}"))
    changes = progress(client, second, pid)["current_meeting_changes"]
    for kind, field, label, key, value in [
        ("task", "title", "编制交付清单", "status", "done"),
        ("conclusion", "content", "采用分批验收", "note", "已收到回执"),
    ]:
        row, = data(client.get(f"{base}/{kind}s"))
        step, = changes[kind + "_changes"]
        assert step["source_minutes_item_id"] == card(m2, kind)
        assert row[field] == step["after_snapshot"][field] == label
        assert row[key] == step["after_snapshot"][key] == value


def test_deleted_project_releases_draft_and_repairs_legacy_mapping(client):
    mid, minutes = round_of(client)
    assign = dict(minutes_item_id=card(minutes, "task"), decision="assign_new", draft_key="group")

    def submit():
        body = confirm_body(client, mid, assign)
        body["new_projects"] = [dict(draft_key="group", name="归档计划")]
        result = data(client.post(f"{BASE}/{mid}/allocations:confirm", json=body))
        return next(r["applied_project_id"] for r in result["allocations"] if r["minutes_item_id"] == assign["minutes_item_id"])

    first = submit()
    assert submit() == first
    data(client.delete(f"{PROJECTS}/{first}"))
    db = client.app.state.db
    with db.read() as s:
        assert not s.scalar(select(MeetingDraftProject.id))
    second = submit()
    assert second != first
    data(client.delete(f"{PROJECTS}/{second}"))
    # 模拟升级前留下的失效映射，重建应与干净库一致。
    with db.write() as s:
        s.add(MeetingDraftProject(meeting_id=mid, draft_key="group", project_id=second))
    third = submit()
    assert third not in (first, second) and submit() == third
    assert [p["id"] for p in data(client.get(PROJECTS))] == [third]


@pytest.mark.parametrize(("kind", "field"), [("task", "title"), ("conclusion", "content")])
def test_meeting_reconfirmation_and_latest_source_refs(client, kind, field):
    pid = project(client)
    url = f"{PROJECTS}/{pid}/{kind}s"
    entity = data(client.post(url, json={field: "初稿"}))
    eid = entity["id"]
    assert entity["last_source_minutes_item_id"] is None and entity["last_source_refs"] == []

    def confirm_from_meeting(payload):
        mid, minutes = round_of(client)
        item = minutes["action_items" if kind == "task" else "conclusions"][0]
        decision = choice(item["id"], pid, "update_" + kind, target=eid)
        apply(client, mid, {**decision, kind + "_payload": payload})
        [row] = data(client.get(url))
        assert row[field] == "更新稿"
        assert row["last_source_meeting_id"] == mid and row["last_source_minutes_item_id"] == item["id"]
        assert row["last_source_refs"] == [{**ref, "meeting_id": mid} for ref in item["source_refs"]]
        assert row["last_source_refs"]
        return row

    # 仅确认出处也产生一条会议事件，撤回它后再展示上一次有效会议的出处。
    previous = confirm_from_meeting({field: "更新稿"})
    row = confirm_from_meeting({})
    event = data(client.get(f"{API}/{kind}s/{eid}/history"))[0]
    assert row["revision_no"] == previous["revision_no"] + 1
    assert event["before_snapshot"] == event["after_snapshot"]
    assert event["source_kind"] == "meeting" and event["source_minutes_item_id"] == row["last_source_minutes_item_id"]
    assert event["source_refs"] == row["last_source_refs"]
    data(client.delete(f"{PROJECTS}/{pid}/meetings/{row['last_source_meeting_id']}"))
    [restored] = data(client.get(url))
    assert restored["last_source_minutes_item_id"] == previous["last_source_minutes_item_id"]
    assert restored["last_source_refs"] == previous["last_source_refs"]

    manual = data(client.patch(f"{url}/{eid}", json={field: "人工修订稿"}))
    assert manual["last_source_meeting_id"] == previous["last_source_meeting_id"]
    assert manual["last_source_minutes_item_id"] is None and manual["last_source_refs"] == []
    assert data(client.get(url)) == [manual]
    err(client.patch(f"{url}/{eid}", json={}), 422, 42213)


def test_minute_clock_and_export(client, config):
    payload = {"title": "筹备会", "meeting_datetime": "2026-12-03T23:34", "raw_text": FIRST}
    m = data(client.post(BASE, json=payload))
    assert (m["meeting_date"], m["meeting_hour"]) == ("2026-12-03", "23:34")
    assert m["meeting_datetime"] == payload["meeting_datetime"]
    mid = m["id"]
    for incorrect in ("2026-02-29T10:08", "2026-12-03T24:00", "2026-12-03T23:60", "2026-12-03T23:34:00"):
        err(client.patch(f"{BASE}/{mid}", json={"meeting_datetime": incorrect}), 422, 42200)
    patch = {"meeting_date": "2026-12-02", "meeting_datetime": "2026-12-04T15:30"}
    m = data(client.patch(f"{BASE}/{mid}", json=patch))
    assert m["meeting_date"] == "2026-12-04" and m["meeting_hour"] == "15:30"
    minutes = data(gen(client, mid))
    url = f"{API}/minutes/{minutes['id']}/export"
    assert "15:30" in client.get(url, params={"format": "md"}).text
    doc = Document(BytesIO(client.get(url, params={"format": "docx"}).content))
    assert "15:30" in doc.element.xml
    book = load_workbook(BytesIO(client.get(url, params={"format": "xlsx"}).content))
    assert any("15:30" in str(c) for sheet in book for row in sheet.values for c in row)
    form = {"title": "表单会", "meeting_datetime": "2026-12-04T00:01"}
    second = data(client.post(BASE, data=form, files={"file": ("会议.txt", FIRST.encode())}))
    assert second["meeting_hour"] == "00:01"
    assert config.llm_model == "deepseek-v4.1-flash-1017"
    assert data(client.get(API + "/system/capabilities"))["llm"]["model"] == config.llm_model
    local = datetime(2026, 12, 3, 15, 30, tzinfo=timezone(timedelta(hours=8)))
    assert utc_iso(local) == "2026-12-03T07:30:00+00:00"
    assert all(m[k].endswith("+00:00") for k in ("created_at", "updated_at"))


def test_manual_crud_sorted_tasks_and_history(client):
    p = project(client)
    base = f"{PROJECTS}/{p}"
    for status in ("cancelled", "todo", "done", "in_progress"):
        data(client.post(base + "/tasks", json={"title": status, "status": status}))
    rows = data(client.get(base + "/tasks"))
    assert [r["status"] for r in rows] == ["in_progress", "done", "todo", "cancelled"]
    task_url = base + "/tasks/" + str(rows[0]["id"])
    edited = data(
        client.patch(task_url, json={"owner": "赵宁", "due_date": "2026-12-05", "progress_note": "开始联络"})
    )
    assert (edited["owner_status"], edited["due_date_status"], edited["due_time_display"]) == (
        "explicit",
        "explicit",
        "2026-12-05",
    )
    assert data(client.delete(task_url))["deleted"]
    assert len(data(client.get(base + "/tasks"))) == 3
    entries = data(client.get(f"{API}/tasks/{edited['id']}/history"))
    assert [e["action"] for e in entries] == ["delete_task", "update_task", "create_task"]
    con = data(client.post(base + "/conclusions", json={"content": "确认蓝色", "note": "主色调"}))
    assert con["conclusion_code"] == "C-001"
    cid = con["id"]
    url = base + f"/conclusions/{cid}"
    assert data(client.patch(url, json={"content": "确认绿色", "note": None}))["revision_no"] == 2
    assert data(client.delete(url))["deleted"] and not data(client.get(base + "/conclusions"))
    records = data(client.get(f"{API}/conclusions/{cid}/history"))
    assert [r["action"] for r in records] == ["delete_conclusion", "update_conclusion", "create_conclusion"]
    assert (
        records[1]["before_snapshot"]["content"] == "确认蓝色"
        and records[1]["after_snapshot"]["content"] == "确认绿色"
    )
    assert all(
        r["source_kind"] == "manual"
        and r["meeting_id"] is None
        and r["source_refs"] == []
        and r["created_at"].endswith("+00:00")
        for r in records + entries
    )
    wrong = project(client, "其他项目")
    err(client.patch(f"{PROJECTS}/{wrong}/conclusions/{cid}", json={"content": "不可改"}), 404, 40401)


@pytest.mark.parametrize("mode", ["remove_meeting", "delete_meeting"])
def test_time_cutoff_and_nested_withdrawal(client, mode):
    pid = project(client)
    base = f"{PROJECTS}/{pid}"

    # 创建顺序和业务时间相反。第三、第四场同一分钟，用 ID 定序。
    def dated(clock):
        m = create(client, FIRST, meeting_datetime=clock)
        return m["id"], data(gen(client, m["id"]))

    b, bm = dated("2026-10-02T12:30")
    a, am = dated("2026-10-01T23:34")
    c, cm = dated("2026-10-02T12:30")
    d, _ = dated("2026-10-03T14:01")
    assert progress(client, a)["selected_project_id"] is None
    first = apply(
        client,
        a,
        choice(card(am, "task"), pid, "create_task", title="制作海报", owner="陈晨"),
        choice(card(am, "conclusion"), pid, "create_conclusion", content="采用蓝色"),
    )
    action = next(r for r in first["allocations"] if r["item_type"] == "action_item")
    tid, cid = action["applied_task_id"], data(client.get(base + "/conclusions"))[0]["id"]
    assert action["confirmed_at"].endswith("+00:00")
    assert action["owner"] == "王悦" and action["applied_payload"]["owner"] == "陈晨"
    data(client.patch(base + f"/tasks/{tid}", json={"description": "仅供项目页", "owner": "人工负责人"}))
    data(client.patch(base + f"/conclusions/{cid}", json={"note": "人工备注"}))
    data(client.post(base + "/tasks", json={"title": "人工独有"}))
    data(client.post(base + "/meetings", json={"meeting_id": d}))
    apply(
        client,
        b,
        choice(
            card(bm, "conclusion"), pid, "update_task", target=tid, status="done", progress_note="海报已发布"
        ),
        choice(card(bm, "task"), pid, "create_task", title="安排发布"),
    )
    apply(client, c, choice(card(cm, "conclusion"), pid, "update_conclusion", target=cid, content="采用绿色"))
    assert [m["id"] for m in data(client.get(base))["meetings"]] == [a, b, c, d]
    early = progress(client, a)
    assert early["linked_projects"][0]["id"] == pid and early["selected_project_id"] == pid
    assert early["before_meeting"] == dict(prior_meetings=[], tasks=[], conclusions=[])
    assert early["current_meeting_changes"]["task_changes"][0]["after_snapshot"]["status"] == "todo"
    before = progress(client, c)["before_meeting"]
    assert [m["id"] for m in before["prior_meetings"]] == [a, b]
    task = next(t for t in before["tasks"] if t["id"] == tid)
    assert len(before["tasks"]) == 2 and (task["status"], task["owner"], task["description"]) == (
        "done",
        "陈晨",
        None,
    )
    assert [s["meeting_id"] for s in task["steps"]] == [a, b]
    changes = progress(client, b)["current_meeting_changes"]["task_changes"]
    update = next(e for e in changes if e["action"] == "update_task")
    assert update["source_item_type"] == "conclusion" and update["source_refs"][0]["meeting_id"] == b
    assert update["before_snapshot"]["owner"] == "陈晨" and update["meeting_datetime"] == "2026-10-02T12:30"
    assert before["conclusions"][0]["content"] == "采用蓝色" and before["conclusions"][0]["note"] is None
    assert progress(client, d)["before_meeting"]["conclusions"][0]["content"] == "采用绿色"
    # 重新修订最早会议的归属，覆盖该会议自身贡献，维持后续会议和人工补丁。
    apply(client, a, choice(card(am, "task"), pid, "create_task", title="制作新版海报"))
    live = next(t for t in data(client.get(base + "/tasks")) if t["id"] == tid)
    assert (live["status"], live["title"], live["owner"]) == ("done", "制作新版海报", "人工负责人")
    assert (
        progress(client, a)["current_meeting_changes"]["task_changes"][0]["after_snapshot"]["owner"] == "陈晨"
    )
    if mode == "delete_meeting":
        data(client.delete(f"{BASE}/{b}"))
    else:
        data(client.delete(base + f"/meetings/{b}"))
    event = data(client.get(base + "/history"))[0]
    assert event["source_kind"] == ("system" if mode == "delete_meeting" else "manual")
    assert event["action"] == mode and event["meeting_deleted"] == (mode == "delete_meeting")
    assert {i["disposition"] for i in event["affected_items"]} == {"reverted", "deleted"}
    assert {i["id"] for i in event["affected_items"]} == {r["target_id"] for r in changes}
    hist = data(client.get(f"{API}/tasks/{tid}/history"))
    assert hist[0]["after_snapshot"]["status"] == "todo" and hist[0]["before_snapshot"]["status"] == "done"
    assert progress(client, c)["before_meeting"]["tasks"][0]["status"] == "todo"
    assert [m["id"] for m in data(client.get(base))["meetings"]] == [a, c, d]
    for mid in (a, c, d):
        data(client.delete(base + f"/meetings/{mid}"))
    assert data(client.get(base))["meetings"] == []
    card_after = data(client.get(f"{BASE}/{a}/minutes"))["action_items"][0]
    assert card_after == am["action_items"][0]


def test_reassignment_unassign_idempotence_and_atomic_failure(client):
    pid, other = project(client), project(client, "宣传")
    mid, minutes = round_of(client)
    iid, cid = card(minutes, "task"), card(minutes, "conclusion")
    allocate = f"{BASE}/{mid}/allocations:confirm"
    body = confirm_body(
        client,
        mid,
        choice(iid, pid, "create_task", title="原任务"),
        choice(cid, pid, "create_conclusion", content="原决定"),
    )
    start = Barrier(2)

    def submit(_):
        start.wait(timeout=5)
        return data(client.post(allocate, json=body))

    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(submit, range(2))
    assert a == b and len(data(client.get(f"{PROJECTS}/{pid}/tasks"))) == 1
    first = next(r for r in a["allocations"] if r["minutes_item_id"] == iid)["applied_task_id"]
    target = data(client.post(f"{PROJECTS}/{other}/tasks", json={"title": "原有任务"}))["id"]
    wrong = confirm_body(
        client,
        mid,
        choice(iid, other, "update_task", target=target, status="done"),
        choice(cid, pid, "update_task", target=target, status="done"),
    )
    err(client.post(allocate, json=wrong), 404, 40401)
    assert data(client.get(f"{PROJECTS}/{pid}/tasks"))[0]["id"] == first
    assert not data(client.get(f"{PROJECTS}/{other}"))["meetings"]
    apply(client, mid, choice(iid, other, "update_task", target=target, status="done"))
    assert (
        not data(client.get(f"{PROJECTS}/{pid}/tasks"))
        and data(client.get(f"{PROJECTS}/{other}/tasks"))[0]["status"] == "done"
    )
    result = apply(client, mid, {"minutes_item_id": iid, "decision": "unassign"})
    assert next(r for r in result["allocations"] if r["minutes_item_id"] == iid)["applied_task_id"] is None
    assert data(client.get(f"{PROJECTS}/{other}/tasks"))[0]["status"] == "todo"
    assert all(e["active"] for e in data(client.get(f"{PROJECTS}/{pid}/history")))
    err(client.post(allocate, json={**body, "request_id": uid()}), 409, 40903)
    assert progress(client, mid, other)["current_meeting_changes"]["task_changes"] == []
    assert len(progress(client, mid)["linked_projects"]) == 2
    err(client.get(f"{BASE}/{mid}/project-progress", params={"project_id": 999}), 422, 42213)


@pytest.mark.parametrize("use_cloud", [True, False])
def test_suggestion_matches_conclusion_to_task(client, config, monkeypatch, use_cloud):
    pid = project(client)
    base = f"{PROJECTS}/{pid}"
    target = data(client.post(base + "/tasks", json={"title": "制作海报"}))["id"]
    dead = data(client.post(base + "/tasks", json={"title": "海报草稿"}))["id"]
    data(client.delete(base + f"/tasks/{dead}"))
    con = data(client.post(base + "/conclusions", json={"content": "场地在学校"}))
    mid, minutes = round_of(client, "陈晨：会议决定海报已定稿发布。")
    iid = card(minutes, "conclusion")
    if use_cloud:

        def answer(ctx, n):
            assert [e["id"] for e in ctx["projects"][0]["tasks"]] == [target]
            assert ctx["projects"][0]["conclusions"][0]["id"] == con["id"] and ctx["items"][0]["quotes"]
            row = dict(minutes_item_id=iid, project_id=pid, target_action="update_task", target_task_id=dead if n == 1 else target,
                       proposed_payload={"status": "done"})
            return {"allocations": [row]}

        calls = cloud(monkeypatch, config, answer)
    else:
        # 无项目上下文的简称不足以确定归属，显式关联后才在该项目内匹配对象。
        empty = data(client.post(f"{BASE}/{mid}/allocations:suggest"))["allocations"][0]
        assert empty["allocation_status"] == "unassigned" and empty["target_task_id"] is None
        data(client.post(base+"/meetings",json={"meeting_id":mid}))
    suggested = data(client.post(f"{BASE}/{mid}/allocations:suggest"))["allocations"][0]
    assert suggested["allocation_status"] == "suggested" and suggested["applied_task_id"] is None
    assert (suggested["target_action"], suggested["target_task_id"]) == ("update_task", target)
    if use_cloud:
        assert suggested["proposed_payload"]["status"] == "done"
        assert len(calls) == 2 and str(target) in calls[1][-1]["content"]
    else:
        # 离线规则只保存这次进展；由模型理解交付结果与整个任务的关系。
        assert "已定稿发布" in suggested["proposed_payload"]["progress_note"]
        assert "status" not in suggested["proposed_payload"]
    assert (
        data(client.get(base + "/tasks"))[0]["status"] == "todo"
        and [p["id"] for p in progress(client,mid)["linked_projects"]] == ([] if use_cloud else [pid])
    )
    apply(client, mid, choice(iid, pid, "update_task", target=target, **suggested["proposed_payload"]))
    assert data(client.get(f"{BASE}/{mid}/minutes"))["conclusions"][0]["project_sync"]["task_id"] == target
    assert data(client.get(base + "/tasks"))[0]["status"] == ("done" if use_cloud else "todo")


def test_confirmed_proposal_does_not_move_live_entry(client, config, monkeypatch):
    pid, other = project(client), project(client, "展览")
    mid, minutes = round_of(client, "王悦：我负责整理报名名单。")
    iid = card(minutes, "task")
    original = apply(client, mid, choice(iid, pid, "create_task", title="报名名单"))["allocations"][0]
    suggestion = dict(minutes_item_id=iid, project_id=other, target_action="create_task", proposed_payload={"title": "展览名单"})
    cloud(monkeypatch, config, lambda *_: {"allocations": [suggestion]})
    rec = data(client.post(f"{BASE}/{mid}/allocations:suggest"))["allocations"][0]
    assert (rec["project_id"], rec["applied_project_id"], rec["applied_task_id"]) == (
        other,
        pid,
        original["applied_task_id"],
    )
    with client.app.state.db.write() as session:
        # 旧库曾把未确认的模型推荐写入已确认行；刷新仍以人工确认结果为准。
        session.scalar(select(MeetingItemAllocation).filter_by(minutes_item_id=iid)).suggestion = suggestion
    saved = data(client.get(f"{BASE}/{mid}/allocations"))["allocations"][0]
    assert rec["suggestion"]["project_id"] == other
    assert (saved["project_id"], saved["suggestion"], saved["allocation_status"]) == (pid, None, "confirmed")
    assert saved["target_task_id"] == original["applied_task_id"] and saved["proposed_payload"]["title"] == "报名名单"
    assert not data(client.get(f"{PROJECTS}/{other}/tasks"))
    assert len(progress(client, mid)["linked_projects"]) == 1


def test_batch_retargets_to_an_entry_freed_in_same_request(client):
    pid = project(client)
    mid, m = round_of(client, "王悦：我负责整理名单。\n李航：我负责联系场地。")
    first, second = [item["id"] for item in m["action_items"]]
    rows = apply(client, mid, choice(first, pid, "create_task"), choice(second, pid, "create_task"))[
        "allocations"
    ]
    targets = {r["minutes_item_id"]: r["applied_task_id"] for r in rows}
    result = apply(
        client,
        mid,
        choice(first, pid, "update_task", target=targets[second], title="安排现场"),
        choice(second, pid, "update_task", target=targets[first], title="联系场地"),
    )
    assert {r["minutes_item_id"]: r["applied_task_id"] for r in result["allocations"]} == {
        first: targets[second],
        second: targets[first],
    }
    assert {r["title"] for r in data(client.get(f"{PROJECTS}/{pid}/tasks"))} == {"安排现场", "联系场地"}


def test_manual_delete_preserves_meeting_projection_and_explicit_recreation(client):
    pid = project(client)
    mid, m = round_of(client, "王悦：我负责整理名单。")
    iid = card(m, "task")
    same = choice(iid, pid, "create_task")
    first = apply(client, mid, same)["allocations"][0]["applied_task_id"]
    original = progress(client, mid)
    data(client.delete(f"{PROJECTS}/{pid}/tasks/{first}"))
    saved = data(client.get(f"{BASE}/{mid}/allocations"))["allocations"][0]
    assert saved["applied_task_id"] is None and progress(client, mid) == original
    assert data(client.get(f"{BASE}/{mid}/minutes"))["action_items"][0]["project_sync"] is None
    assert apply(client, mid, same)["allocations"][0]["applied_task_id"] != first


def test_late_validation_rolls_back_new_project_and_its_history(client):
    mid, m = round_of(client)
    body = confirm_body(
        client,
        mid,
        {
            "minutes_item_id": card(m, "conclusion"),
            "decision": "assign_new",
            "draft_key": "exhibit",
            "target_action": "create_conclusion",
            "conclusion_payload": {"content": "确定展位"},
        },
        {
            "minutes_item_id": card(m, "task"),
            "decision": "assign_new",
            "draft_key": "exhibit",
            "target_action": "create_task",
            "task_payload": {"status": None},
        },
    )
    body["new_projects"] = [{"draft_key": "exhibit", "name": "展览"}]
    err(client.post(f"{BASE}/{mid}/allocations:confirm", json=body), 422, 42213)
    assert not data(client.get(PROJECTS)) and progress(client, mid)["linked_projects"] == []
    assert data(client.get(f"{BASE}/{mid}/allocations"))["allocation_revision"] == 0


def test_split_drafts_and_candidate_filters(client):
    a = project(client, "预算")
    mid, m = round_of(client, "王悦：我负责整理报名名单。\n陈晨：我负责整理预算。\n李航：我负责联系场地。", a)
    url = f"{BASE}/{mid}/allocations"
    suggested = data(client.post(url + ":suggest"))
    assert len(suggested["allocations"]) == 3
    assert data(client.get(BASE, params={"project_id":a, "include_candidates":False})) == []
    assert data(client.get(BASE, params={"project_id":a, "include_candidates":True}))[0]["projects"][0]["relation_source"] == "candidate"
    ids = [i["id"] for i in m["action_items"]]
    assert len(ids) == 3
    body = dict(request_id=uid(), expected_minutes_revision=1, expected_allocation_revision=0,
        allocations=[dict(minutes_item_id=ids[0], decision="assign_new", draft_key="group"),
                     dict(minutes_item_id=ids[1], decision="assign_existing", project_id=a)],
        new_projects=[dict(draft_key="group", name="现场")])
    stamp = data(client.get(f"{BASE}/{mid}"))["updated_at"]
    split = data(client.post(url + ":confirm", json=body))
    updated = data(client.get(f"{BASE}/{mid}"))["updated_at"]
    assert updated > stamp
    assert data(client.post(url + ":confirm", json=body)) == split
    err(client.post(url + ":confirm", json={**body, "new_projects":[]}), 409, 40906)
    assert data(client.get(BASE))[0]["updated_at"] == updated
    b = next(i["project_id"] for i in split["allocations"] if i["minutes_item_id"] == ids[0])
    split = data(client.post(url + ":confirm", json={**body, "request_id":uid(), "expected_allocation_revision":1,
        "allocations":[dict(minutes_item_id=ids[2], decision="assign_new", draft_key="group")]}))
    assert [r["project_id"] for r in split["allocations"]] == [b, a, b]
    assert len(data(client.get(PROJECTS))) == 2
    assert data(client.get(f"{BASE}/{mid}/project-progress",params={"project_id":b}))["current_meeting_changes"]["project_created_in_meeting"]
    assert not data(client.get(f"{BASE}/{mid}/project-progress",params={"project_id":a}))["current_meeting_changes"]["project_created_in_meeting"]
    assert len(data(client.get(f"{PROJECTS}/{a}/tasks"))) == 1 and len(data(client.get(f"{PROJECTS}/{b}/tasks"))) == 2
    assert data(client.get(BASE, params={"project_id":a, "include_candidates":False}))[0]["id"] == mid
    other, other_m = round_of(client)
    err(client.post(url + ":confirm", json={**body, "request_id":uid(), "expected_allocation_revision":2,
        "allocations":[dict(minutes_item_id=other_m["action_items"][0]["id"], decision="unassign")]}), 422, 42213)

    assert data(client.patch(f"{PROJECTS}/{a}", json={"name": "预算复核"}))["name"] == "预算复核"
    before = data(client.get(f"{BASE}/{mid}/minutes"))
    data(client.delete(f"{PROJECTS}/{a}"))
    err(client.get(f"{PROJECTS}/{a}"), 404, 40401)
    after = data(client.get(f"{BASE}/{mid}/minutes"))
    assert after["summary"] == before["summary"]
    assert [(i["content"], i["source_refs"]) for i in after["action_items"]] == [
        (i["content"], i["source_refs"]) for i in before["action_items"]]
    assert after["action_items"][1]["project_sync"] is None
    data(client.post(f"{BASE}/{mid}/documents", json={"raw_text": "现已重新核对。", "confirm_overwrite": True}))
    assert data(client.get(f"{PROJECTS}/{b}"))["meetings"][0]["needs_resync"]


@pytest.mark.parametrize("kind", ["task", "conclusion"])
def test_confirm_guards_target_before_batch_and_replays(client, kind):
    pid = project(client)
    base = f"{PROJECTS}/{pid}/{kind}s"
    field = "title" if kind == "task" else "content"
    target = data(client.post(base, json={field: "原值"}))
    mid, minutes = round_of(client)
    other = "conclusion" if kind == "task" else "task"
    create_row = dict(minutes_item_id=card(minutes, other), decision="assign_new", draft_key="a")
    update_row = choice(card(minutes, kind), pid, "update_" + kind, target=target["id"], **{field: "会议更新"})
    update_row["expected_target_revision"] = target["revision_no"]
    body = confirm_body(client, mid, create_row, update_row)
    body["new_projects"] = [dict(draft_key="a", name="设备校验")]
    url = f"{BASE}/{mid}/allocations:confirm"
    latest = data(client.patch(f"{base}/{target['id']}", json={field: "另一窗口"}))
    err(client.post(url, json=body), 409, 40901)
    assert data(client.get(base)) == [latest] and len(data(client.get(PROJECTS))) == 1
    assert data(client.get(f"{BASE}/{mid}/allocations"))["allocation_revision"] == body["expected_allocation_revision"]
    update_row["expected_target_revision"] = latest["revision_no"]
    saved = data(client.post(url, json=body))
    assert data(client.post(url, json=body)) == saved
    assert data(client.get(base))[0]["revision_no"] == latest["revision_no"] + 1


@pytest.mark.parametrize("path", ["delete", "unlink", "withdraw"])
def test_withdraw_origin_clears_dangling_explicit_status(client, path):
    pid = project(client)
    base = f"{PROJECTS}/{pid}"
    first, m1 = round_of(client, "王悦：我负责明天提交清单。")
    apply(client, first, choice(card(m1, "task"), pid, "create_task"))
    task, = data(client.get(base + "/tasks"))
    assert task["owner"] and task["due_date"]
    second, m2 = round_of(client)
    apply(client, second, choice(card(m2, "task"), pid, "update_task", target=task["id"],
                                 owner_status="explicit", due_date_status="explicit"))
    if path == "withdraw":
        data(gen(client, first, mode="regenerate", confirm_overwrite=True))
        stale, = data(client.get(base))["stale_items"]
        data(client.post(base + "/stale-items:resolve", json=dict(
            expected_event_ids=stale["event_ids"],
            entity_type="task", entity_id=task["id"], source_meeting_id=first, decision="withdraw")))
    else:
        data(client.delete(f"{BASE}/{first}" if path == "delete" else f"{base}/meetings/{first}"))
    current, = data(client.get(base + "/tasks"))
    step, = progress(client, second, pid)["current_meeting_changes"]["task_changes"]
    for row in (current, step["after_snapshot"]):
        assert row["owner"] is row["due_date"] is row["due_date_raw"] is None
        assert row["owner_status"] == row["due_date_status"] == "unmentioned"


def test_concurrent_meetings_compete_for_same_target(client):
    pid = project(client)
    base = f"{PROJECTS}/{pid}/tasks"
    task = data(client.post(base, json={"title": "首稿"}))
    requests = []
    for title in ("修订一", "修订二"):
        mid, minutes = round_of(client)
        update = choice(card(minutes, "task"), pid, "update_task", target=task["id"], title=title)
        update["expected_target_revision"] = task["revision_no"]
        update["write_mode"] = update.pop("target_action")
        requests.append((f"{BASE}/{mid}/allocations:confirm", confirm_body(client, mid, update)))

    ready = Barrier(2)

    def submit(args):
        ready.wait(timeout=5)
        return client.post(args[0], json=args[1])

    with ThreadPoolExecutor(2) as pool:
        saved, rejected = sorted(pool.map(submit, requests), key=lambda r: r.status_code)
    err(rejected, 409, 40901)
    current, = data(client.get(base))
    assert current["revision_no"] == task["revision_no"] + 1
    assert current["last_source_meeting_id"] == data(saved)["meeting_id"]
