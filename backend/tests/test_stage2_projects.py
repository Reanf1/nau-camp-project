"""从公开 API 驱动会议归属、项目比对、变更历史和双向同步。"""
import json
from uuid import uuid4

from pydantic import SecretStr
import pytest

from app.services import llm_client
from conftest import BASE, create, data, err, gen

API = "/api/v1"
PROJECTS = API + "/projects"
FIRST = "王悦：我负责整理报名名单。\n陈晨：会议决定采用蓝色方案。"


def uid():
    return str(uuid4())


def project(c, name="活动筹备"):
    return data(c.post(PROJECTS, json={"name": name}))["id"]


def revisions(c, pid):
    return data(c.get(f"{PROJECTS}/{pid}"))["state_revision"]


def round_of(c, raw=FIRST, pid=None):
    m = create(c, raw, project_id=pid)
    mid = m["id"]
    return mid, data(gen(c, mid))


def allocate(c, mid, pid, ids=None):
    base = f"{BASE}/{mid}/allocations"
    current = data(c.get(base))
    ids = ids or [a["minutes_item_id"] for a in current["allocations"]]
    body = dict(request_id=uid(), expected_minutes_revision=current["minutes_revision"],
                expected_allocation_revision=current["allocation_revision"], allocations=[
                    dict(minutes_item_id=i, decision="assign_existing", project_id=pid) for i in ids])
    return data(c.post(base + ":confirm", json=body))


def legacy_allocate(c, mid, pid):
    """模拟 v002 已确认归属但尚未审批的数据，用于旧批次兼容回归。"""
    from app.models.projects import MeetingItemAllocation
    from app.services.project_store import link_project
    rows = data(c.get(f"{BASE}/{mid}/allocations"))["allocations"]
    with c.app.state.db.write() as session:
        link_project(session, mid, pid)
        for row in rows:
            session.add(MeetingItemAllocation(minutes_item_id=row["minutes_item_id"], meeting_id=mid,
                                              project_id=pid, status="confirmed"))


def batch(c, pid, mid):
    return data(c.post(f"{PROJECTS}/{pid}/meetings/{mid}/reviews:generate"))


def choices(review):
    result = {}
    for kind in ("task", "fact"):
        result[kind + "_decisions"] = [dict(change_id=c["id"], decision="create_new" if c["change_type"] == "create" else
            "apply_existing") for c in review[kind + "_changes"] if c["status"] == "pending"]
    return result


def resolve(c, review, **decisions):
    return data(c.post(f"{API}/project-reviews/{review['id']}:resolve", json={
        "request_id":uid(), **(decisions or choices(review))}))


def manual(c, pid, kind, payload, target=None):
    return data(c.post(f"{PROJECTS}/{pid}/manual-changes", json=dict(request_id=uid(), entity_type=kind,
        expected_state_revision=revisions(c, pid), target_id=target, payload=payload, change_reason="负责人复核")))


def seed(c):
    pid = project(c)
    mid, minutes = round_of(c, pid=pid)
    allocate(c, mid, pid)
    return pid, mid, minutes


def cloud(monkeypatch, config, answer):
    """替换模型传输层；真实提示词、JSON 解析、一次修复与数据库写入仍贯通。"""
    config.llm_mode, config.llm_api_key = "openai", SecretStr("local-test")
    class Client:
        def close(self):
            pass
    monkeypatch.setattr(llm_client, "build_client", lambda _: Client())
    calls = []
    def respond(client, cfg, messages, deadline, stats):
        calls.append([m.copy() for m in messages])
        return json.dumps(answer(json.loads(messages[1]["content"]), len(calls)), ensure_ascii=False)
    monkeypatch.setattr(llm_client, "_read_completion", respond)
    return calls


def proposal(item, action, payload, **kwargs):
    return dict(source_minutes_item_id=item["id"], evidence_ids=[r["id"] for r in item["evidence"]],
                change_type=action, change_reason="根据本轮会议", proposed_payload=payload, **kwargs)


def test_split_drafts_and_candidate_filters(client):
    a = project(client, "预算")
    mid, m = round_of(client, "王悦：我负责整理报名名单。\n陈晨：我负责整理预算。\n李航：我负责联系场地。", a)
    url = f"{BASE}/{mid}/allocations"
    suggested = data(client.post(url + ":suggest"))
    assert len(suggested["allocations"]) == 3
    assert data(client.get(BASE, params={"project_id":a, "include_candidates":False})) == []
    assert data(client.get(BASE, params={"project_id":a, "include_candidates":True}))[0]["projects"][0]["relation_source"] == "candidate"
    review_url = f"{PROJECTS}/{a}/meetings/{mid}/reviews"
    assert data(client.get(review_url + "/latest")) is None
    err(client.post(review_url + ":generate"), 422, 42215)
    ids = [i["id"] for i in m["action_items"]]
    assert len(ids) == 3
    body = dict(request_id=uid(), expected_minutes_revision=1, expected_allocation_revision=0,
        allocations=[dict(minutes_item_id=ids[0], decision="assign_new", draft_key="group"),
                     dict(minutes_item_id=ids[1], decision="assign_existing", project_id=a)],
        new_projects=[dict(draft_key="group", name="现场")])
    split = data(client.post(url + ":confirm", json=body))
    assert data(client.post(url + ":confirm", json=body)) == split
    err(client.post(url + ":confirm", json={**body, "new_projects":[]}), 409, 40906)
    b = next(i["project_id"] for i in split["allocations"] if i["minutes_item_id"] == ids[0])
    split = data(client.post(url + ":confirm", json={**body, "request_id":uid(), "expected_allocation_revision":1,
        "allocations":[dict(minutes_item_id=ids[2], decision="assign_new", draft_key="group")]}))
    assert [r["project_id"] for r in split["allocations"]] == [b, a, b]
    assert len(data(client.get(PROJECTS))) == 2
    assert data(client.get(f"{BASE}/{mid}/project-progress",params={"project_id":b}))["current_meeting_changes"]["project_created_in_meeting"]
    assert not data(client.get(f"{BASE}/{mid}/project-progress",params={"project_id":a}))["current_meeting_changes"]["project_created_in_meeting"]
    assert len(data(client.get(f"{PROJECTS}/{a}/tasks"))) == 1 and len(data(client.get(f"{PROJECTS}/{b}/tasks"))) == 2
    err(client.post(review_url+":generate"),409,40903)
    assert data(client.get(BASE, params={"project_id":a, "include_candidates":False}))[0]["id"] == mid
    other, other_m = round_of(client)
    err(client.post(url + ":confirm", json={**body, "request_id":uid(), "expected_allocation_revision":2,
        "allocations":[dict(minutes_item_id=other_m["action_items"][0]["id"], decision="unassign")]}), 422, 42213)


@pytest.mark.parametrize("flaw", ["empty", "wrong_refs", "metric_key", "conclusion_task"])
def test_review_repair_and_payload_cleanup(client, config, monkeypatch, flaw):
    pid = project(client)
    mid, _ = round_of(client)
    legacy_allocate(client, mid, pid)
    expected = []
    def answer(ctx, n):
        item = next(i for i in ctx["items"] if i["item_type"] == "conclusion")
        fact = proposal(item, "create", {"title":"口径", "fact_type":"arrangement", "current_value":"蓝色",
                                        "metric_key":"unused", "conflict_notes":None})
        result = dict(task_changes=[], fact_changes=[fact])
        if n == 1:
            if flaw == "empty":
                result["fact_changes"] = []
                expected.append("空项目")
            elif flaw == "wrong_refs":
                fact["evidence_ids"] = [next(i for i in ctx["items"] if i["id"] != item["id"])["evidence"][0]["id"]]
                expected.extend([f"source_minutes_item_id={item['id']}", f"无效 evidence_ids={fact['evidence_ids']}",
                                 f"允许 evidence_ids={[r['id'] for r in item['evidence']]}"])
            elif flaw == "metric_key":
                fact["proposed_payload"].update(fact_type="metric", metric_key=None)
                expected.extend([f"source_minutes_item_id={item['id']}", "缺少 metric_key"])
            else:
                result = dict(task_changes=[proposal(item, "create", {"title":"错误任务"})],fact_changes=[])
                expected.extend([f"source_minutes_item_id={item['id']}", "不能创建任务"])
        return result
    calls = cloud(monkeypatch, config, answer)
    result = batch(client, pid, mid)
    assert len(calls) == 2
    assert all(s in calls[1][-1]["content"] for s in expected)
    assert result["fact_changes"][0]["proposed_payload"] == {"title":"口径","fact_type":"arrangement","current_value":"蓝色"}


def test_partial_resolve_idempotency_and_rejection(client):
    pid = project(client)
    mid, _ = round_of(client)
    legacy_allocate(client, mid, pid)
    r = batch(client, pid, mid)
    assert not data(client.get(f"{PROJECTS}/{pid}/tasks"))
    url = f"{API}/project-reviews/{r['id']}:resolve"
    apply = dict(request_id=uid(), task_decisions=[dict(change_id=r["task_changes"][0]["id"], decision="create_new",
                                                         payload_override={"owner":"陈晨","owner_status":"explicit"})])
    first = data(client.post(url, json=apply))
    assert first["status"] == "partially_resolved" and first["expected_state_revision"] == 1
    assert batch(client, pid, mid) == first
    assert data(client.post(url, json=apply)) == first
    err(client.post(url, json={**apply,"task_decisions":[dict(change_id=1,decision="reject")]}), 409, 40906)
    r = resolve(client, r, fact_decisions=[dict(change_id=r["fact_changes"][0]["id"], decision="reject")])
    assert r["status"] == "resolved" and r["expected_state_revision"] == revisions(client, pid) == 1
    assert data(client.get(f"{PROJECTS}/{pid}/facts")) == []
    assert data(client.get(f"{BASE}/{mid}/minutes"))["action_items"][0]["owner"] == "王悦"


@pytest.mark.parametrize("status,display", [("todo","未完成"),("in_progress","进行中"),("done","已完成"),("cancelled","已取消")])
def test_t2_manual_preserves_meeting_export_and_delete_project(client, status, display):
    pid, mid, minutes = seed(client)
    task, = data(client.get(f"{PROJECTS}/{pid}/tasks"))
    fact, = data(client.get(f"{PROJECTS}/{pid}/facts"))
    manual(client, pid, "task", dict(status=status, owner="李航", due_date="2026-12-05", progress_note="名单已复核"), task["id"])
    manual(client, pid, "fact", dict(current_value="绿色", conflict_notes="保留复核说明"), fact["id"])
    saved = data(client.get(f"{BASE}/{mid}/minutes"))
    action, conclusion = saved["action_items"][0], saved["conclusions"][0]
    assert {k:v for k,v in action.items() if k!="project_sync"} == {
        k:v for k,v in minutes["action_items"][0].items() if k!="project_sync"}
    assert action["project_sync"]["status"] == status
    assert action["project_sync"]["task_code"] == "T-001" and action["project_sync"]["progress_note"] == "名单已复核"
    assert conclusion["project_sync"]["current_value"] == "绿色" and conclusion["project_sync"]["conflict_notes"] == "保留复核说明"
    exported = client.get(f"{API}/minutes/{saved['id']}/export?format=md").text
    assert "未完成" in exported and "名单已复核" not in exported
    assert saved["summary"] == minutes["summary"] and conclusion["content"] == minutes["conclusions"][0]["content"]
    assert action["source_refs"] == minutes["action_items"][0]["source_refs"]
    doc = data(client.get(f"{BASE}/{mid}/document"))
    data(client.delete(f"{PROJECTS}/{pid}"))
    after = data(client.get(f"{BASE}/{mid}/minutes"))
    for group in ("conclusions","action_items"):
        assert after[group][0] == {**saved[group][0], "project_sync":None}
    assert after["summary"] == saved["summary"] and data(client.get(f"{BASE}/{mid}/document")) == doc
    assert data(client.get(f"{BASE}/{mid}"))["projects"] == []
    assert data(client.get(f"{BASE}/{mid}"))["allocation_revision"] == 2
    # 只有用户在 T1 自己编辑了卡片，导出才反映这次状态修改。
    data(client.patch(f"{API}/minutes/{saved['id']}",json={"revision_no":saved["revision_no"],
        "items":[{"id":action["id"],"status":"open" if status=="todo" else status}]}))
    assert display in client.get(f"{API}/minutes/{saved['id']}/export?format=md").text


def test_followup_conflict_dual_sources_and_rollback(client, config, monkeypatch):
    pid, first, original = seed(client)
    mid, second = round_of(client, "王悦：我负责提交报名名单。\n陈晨：会议决定采用绿色方案。")
    legacy_allocate(client, mid, pid)
    before = data(client.get(f"{BASE}/{first}/minutes"))
    task, = data(client.get(f"{PROJECTS}/{pid}/tasks"))
    fact, = data(client.get(f"{PROJECTS}/{pid}/facts"))
    def followup(ctx, _):
        t = next(i for i in ctx["items"] if i["item_type"] == "action_item")
        f = next(i for i in ctx["items"] if i["item_type"] == "conclusion")
        return dict(task_changes=[proposal(t, "complete", dict(progress_note="名单确认",owner="陈晨",due_date="2026-12-04"),
                                           target_task_id=task["id"])],
                    fact_changes=[proposal(f, "mark_conflict",dict(current_value="绿色",conflict_notes="蓝色与绿色冲突"),
                                           target_fact_id=fact["id"])])
    cloud(monkeypatch, config, followup)
    r = resolve(client, batch(client, pid, mid))
    changed = r["fact_changes"][0]
    assert {(ref["meeting_id"], ref["document_id"]) for ref in changed["source_refs"]} == {
        (first, original["document_id"]),(mid,second["document_id"])}
    for ref in changed["source_refs"]:
        doc = data(client.get(f"{BASE}/{ref['meeting_id']}/documents/{ref['document_id']}"))
        assert doc["normalized_text"][ref["char_start"]:ref["char_end"]] == ref["quote"]
    for m in (mid, first):
        saved = data(client.get(f"{BASE}/{m}/minutes"))
        sync = saved["conclusions"][0]["project_sync"]
        assert sync["current_value"] == fact["current_value"] and sync["status"] == "conflict"
    task_after, = data(client.get(f"{PROJECTS}/{pid}/tasks"))
    assert task_after["last_source_meeting_title"] == data(client.get(f"{BASE}/{mid}"))["title"] and not task_after["last_source_meeting_deleted"]
    action = data(client.get(f"{BASE}/{first}/minutes"))["action_items"][0]
    assert action["status"] == "open" and action["owner"] == "王悦" and action["due_date"] is None
    assert action["project_sync"]["status"] == "done"
    data(client.delete(f"{BASE}/{mid}"))
    restored = data(client.get(f"{BASE}/{first}/minutes"))
    assert restored["action_items"][0]["project_sync"] == before["action_items"][0]["project_sync"]
    assert restored["conclusions"][0]["project_sync"] == before["conclusions"][0]["project_sync"]
    for field in ("status","owner","owner_status","due_date","due_date_status","due_date_raw","due_time_display","content","source_refs"):
        assert restored["action_items"][0][field] == before["action_items"][0][field]
    assert data(client.get(f"{PROJECTS}/{pid}/facts"))[0]["last_source_meeting_id"] == first
    assert data(client.get(f"{BASE}/{mid}/documents/{second['document_id']}"))["is_deleted"]
    data(client.delete(f"{BASE}/{first}"))
    assert data(client.get(f"{PROJECTS}/{pid}"))["meetings"] == []
    assert data(client.get(f"{PROJECTS}/{pid}/tasks")) == []


def test_manual_entities_survive_meeting_cleanup_and_task_migration(client):
    pid, mid, minutes = seed(client)
    dest = project(client, "执行组")
    task, = data(client.get(f"{PROJECTS}/{pid}/tasks"))
    base = f"{BASE}/{mid}/allocations"
    wrong = dict(request_id=uid(),expected_minutes_revision=1,expected_allocation_revision=0,
        allocations=[dict(minutes_item_id=task["origin_minutes_item_id"], decision="assign_existing", project_id=dest)])
    err(client.post(base+":confirm", json=wrong),409,40903)
    manual(client, dest, "task", {"title":"目标项目已有事项"})
    body = dict(request_id=uid(), target_project_id=dest, expected_task_revision=1, expected_source_state_revision=1,
                expected_target_state_revision=1, change_reason="更正归属")
    url = f"{API}/tasks/{task['id']}:migrate"
    moved = data(client.post(url,json=body))
    assert (moved["id"],moved["task_code"],moved["origin_minutes_item_id"]) == (task["id"],"T-002",task["origin_minutes_item_id"])
    assert data(client.post(url,json=body)) == moved
    assert data(client.get(f"{BASE}/{mid}/minutes"))["action_items"][0]["project_sync"]["project_id"] == dest
    assert "delete_task" in [h["action"] for h in data(client.get(f"{PROJECTS}/{pid}/history"))]
    assert data(client.get(f"{API}/tasks/{task['id']}/history"))[0]["source_kind"] == "manual"
    assert manual(client, pid, "task", {"title":"手工记录"})["task_code"] == "T-002"
    data(client.delete(f"{BASE}/{mid}"))
    assert [t["title"] for t in data(client.get(f"{PROJECTS}/{pid}/tasks"))] == ["手工记录"]
    assert [t["title"] for t in data(client.get(f"{PROJECTS}/{dest}/tasks"))] == ["目标项目已有事项"]


@pytest.mark.parametrize("edit", ["text","minutes","regenerate"])
def test_upstream_invalidates_pending_review(client, edit):
    pid = project(client)
    mid, minutes = round_of(client)
    legacy_allocate(client,mid,pid)
    r = batch(client,pid,mid)
    assert not data(client.get(f"{PROJECTS}/{pid}"))["meetings"][0]["needs_resync"]
    if edit == "text":
        data(client.post(f"{BASE}/{mid}/documents",json=dict(raw_text="新原文。",confirm_overwrite=True)))
    elif edit == "minutes":
        data(client.patch(f"{API}/minutes/{minutes['id']}",json=dict(revision_no=1,summary="更正摘要。")))
    else:
        data(gen(client, mid, mode="regenerate",confirm_overwrite=True))
        assert all(a["status"] == "unassigned" for a in data(client.get(f"{BASE}/{mid}/allocations"))["allocations"])
    assert data(client.get(f"{PROJECTS}/{pid}"))["meetings"][0]["needs_resync"]
    assert data(client.get(f"{PROJECTS}/{pid}/meetings/{mid}/reviews/latest"))["status"] == "stale"
    err(client.post(f"{API}/project-reviews/{r['id']}:resolve",json={"request_id":uid(),**choices(r)}),409,40903)


def test_distinct_metrics_and_partial_risk(client, config, monkeypatch):
    pid = project(client)
    keys = ["planned_count","venue_capacity","registered_count","intent_count","total_budget"]
    texts = ["计划人数80人","场地容量60人","报名56人","意向人数90人","总预算800元"]
    for key, value in zip(keys,texts):
        manual(client,pid,"fact",dict(title=key, fact_type="metric",metric_key=key,current_value=value))
    manual(client,pid,"fact",dict(title="网络风险",fact_type="risk",current_value="网络仍不稳定"))
    mid, _ = round_of(client, "陈晨：会议决定采用备用设备。")
    legacy_allocate(client,mid,pid)
    # 给模型部分完成的证据，只变动安排，已有风险及五种数字不动。
    def answer(ctx, _):
        return dict(task_changes=[],fact_changes=[proposal(ctx["items"][0],"create",
            dict(title="测试安排",fact_type="arrangement",current_value="改用备用设备"))])
    calls = cloud(monkeypatch,config,answer)
    resolve(client,batch(client,pid,mid))
    prompt = calls[0][0]["content"]
    assert all(k in prompt for k in keys) and "部分完成不得解除" in prompt
    facts = data(client.get(f"{PROJECTS}/{pid}/facts"))
    assert {f["metric_key"]:f["current_value"] for f in facts if f["metric_key"]} == dict(zip(keys,texts))
    assert next(f for f in facts if f["fact_type"]=="risk")["status"] == "active"


@pytest.mark.parametrize("same_metric", [False,True])
def test_atomic_conflict_and_candidate_revision(client, config, monkeypatch, same_metric):
    pid = project(client)
    targets = [manual(client,pid,"task",dict(title=t))["id"] for t in ("准备名单","整理名单")]
    mid, _ = round_of(client, "王悦：我负责整理名单。\n陈晨：我负责提交名单。")
    legacy_allocate(client,mid,pid)
    def answer(ctx, _):
        if same_metric:
            return dict(task_changes=[],fact_changes=[proposal(i, "create", dict(
                title="人数",fact_type="metric",metric_key="planned_count",current_value="80人")) for i in ctx["items"]])
        return dict(task_changes=[proposal(i, "progress_update", {"progress_note":"核对中"},candidate_ids=targets)
                                  for i in ctx["items"]],fact_changes=[])
    cloud(monkeypatch,config,answer)
    r = batch(client,pid,mid)
    body = choices(r)
    if not same_metric:
        for d in body["task_decisions"]:
            d["target_task_id"] = targets[0]
    url = f"{API}/project-reviews/{r['id']}:resolve"
    err(client.post(url,json={"request_id":uid(),**body}),409,40907)
    assert revisions(client,pid) == 2 and not data(client.get(f"{PROJECTS}/{pid}/facts"))
    latest = data(client.get(f"{PROJECTS}/{pid}/meetings/{mid}/reviews/latest"))
    assert all(c["status"] == "pending" for c in latest["task_changes"] + latest["fact_changes"])
    if not same_metric:
        body["task_decisions"][1]["target_task_id"] = 9999
        err(client.post(url,json={"request_id":uid(),**body}),422,42213)
        body["task_decisions"][1]["target_task_id"] = targets[1]
        assert resolve(client,r,**body)["status"] == "resolved"


def test_review_lease_failure_retry_and_late_release(client, config, monkeypatch):
    from app.services import project_llm
    from app.models.projects import ProjectReview
    from app.db.base import utcnow
    from sqlalchemy import select

    pid = project(client)
    mid, _ = round_of(client)
    legacy_allocate(client, mid, pid)
    path = f"{PROJECTS}/{pid}/meetings/{mid}/reviews"
    original = project_llm.compare
    def interrupted(*args):
        concurrent = client.post(path + ":generate")
        err(concurrent, 409, 40902)
        with client.app.state.db.write() as session:
            row = session.scalar(select(ProjectReview))
            row.lease_expires_at = utcnow()
        return original(*args)
    monkeypatch.setattr(project_llm, "compare", interrupted)
    err(client.post(path + ":generate"), 409, 40903)
    failure = data(client.get(path + "/latest"))
    assert failure["status"] == "failed" and not (failure["task_changes"] or failure["fact_changes"])
    monkeypatch.setattr(project_llm, "compare", original)
    assert batch(client,pid,mid)["id"] == failure["id"]


def test_risk_guard_repairs_partial_resolution(client, config, monkeypatch):
    pid = project(client)
    risk = manual(client,pid,"fact",dict(title="网络风险",fact_type="risk",current_value="网络不稳定"))
    mid, _ = round_of(client,"陈晨：会议决定采用备用设备，网络仍不稳定。")
    legacy_allocate(client,mid,pid)
    def answer(ctx, n):
        action = "resolve" if n == 1 else "update"
        fact = proposal(ctx["items"][0], action, dict(current_value="备用设备已测试，网络仍不稳定"),
                        target_fact_id=risk["id"], risk_fully_resolved=False)
        return dict(task_changes=[], fact_changes=[fact])
    calls = cloud(monkeypatch,config,answer)
    resolve(client,batch(client,pid,mid))
    assert len(calls) == 2 and "部分完成应保留开放风险" in calls[1][-1]["content"]
    fact, = data(client.get(f"{PROJECTS}/{pid}/facts"))
    assert fact["status"] == "active" and "网络仍不稳定" in fact["current_value"]


def test_replay_middle_meeting_and_fourth_round(client, config, monkeypatch):
    pid, first, _ = seed(client)
    task, = data(client.get(f"{PROJECTS}/{pid}/tasks"))
    later = []
    for name in ("第二版", "第三版", "第四版"):
        mid, _ = round_of(client,f"王悦：我负责提交{name}名单。")
        legacy_allocate(client,mid,pid)
        later.append(mid)
    patches = iter([dict(owner="李航"), dict(progress_note="三轮核对"), dict(status="done")])
    def answer(ctx, _):
        return dict(task_changes=[proposal(ctx["items"][0],"modify",next(patches),target_task_id=task["id"])],fact_changes=[])
    cloud(monkeypatch,config,answer)
    for mid in later:
        resolve(client,batch(client,pid,mid))
    data(client.delete(f"{BASE}/{later[0]}"))
    card = data(client.get(f"{BASE}/{first}/minutes"))["action_items"][0]
    assert (card["owner"],card["status"],card["project_sync"]["progress_note"]) == ("王悦","open","三轮核对")
    assert card["project_sync"]["status"] == "done"
    data(client.delete(f"{BASE}/{later[2]}"))
    card = data(client.get(f"{BASE}/{first}/minutes"))["action_items"][0]
    assert (card["owner"],card["status"],card["project_sync"]["progress_note"]) == ("王悦","open","三轮核对")
    assert data(client.get(f"{PROJECTS}/{pid}/tasks"))[0]["last_source_meeting_id"] == later[1]


def test_archived_metric_restoration_and_project_edit(client, config, monkeypatch):
    pid = project(client)
    data(client.patch(f"{PROJECTS}/{pid}",json={"name":"校内报名","description":"核对正式报名人数"}))
    detail = data(client.get(f"{PROJECTS}/{pid}"))
    assert (detail["name"],detail["description"],detail["state_revision"]) == ("校内报名","核对正式报名人数",0)
    fact = manual(client,pid,"fact",dict(fact_type="metric", title="报名人数", current_value="40人",metric_key="registered_count"))
    manual(client,pid,"fact",dict(status="archived"),fact["id"])
    mid, _ = round_of(client,"陈晨：会议决定采纳报名人数56人的统计。")
    legacy_allocate(client,mid,pid)
    def answer(ctx, _):
        return dict(task_changes=[],fact_changes=[proposal(ctx["items"][0],"create",dict(
            fact_type="metric",title="正式报名",current_value="56人",metric_key="registered_count"))])
    cloud(monkeypatch,config,answer)
    history = resolve(client,batch(client,pid,mid))["fact_changes"]
    assert history[0]["change_type"] == "restore"
    restored, = data(client.get(f"{PROJECTS}/{pid}/facts"))
    assert (restored["id"],restored["status"],restored["current_value"]) == (fact["id"],"active","56人")


def test_zero_changes_cache_and_expiration_on_other_meeting(client, config, monkeypatch):
    pid = project(client)
    manual(client,pid,"task",{"title":"已有任务"})
    mid1, _ = round_of(client)
    mid2, _ = round_of(client)
    for mid in (mid1,mid2):
        legacy_allocate(client,mid,pid)
    calls = cloud(monkeypatch,config,lambda ctx,n: dict(fact_changes=[],task_changes=[] if n == 1 else [
        proposal(next(i for i in ctx["items"] if i["item_type"]=="action_item"),"create",{})]))
    first = batch(client,pid,mid1)
    assert first["status"] == "resolved" and batch(client,pid,mid1) == first and len(calls)==1
    second = batch(client,pid,mid2)
    manual(client,pid,"task",{"title":"人工推进"})
    err(client.post(f"{API}/project-reviews/{second['id']}:resolve",json={"request_id":uid(),**choices(second)}),409,40903)
    assert data(client.get(f"{PROJECTS}/{pid}/meetings/{mid2}/reviews/latest"))["status"]=="stale"


def test_simultaneous_approval_writes_once(client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    pid = project(client)
    mid, _ = round_of(client)
    legacy_allocate(client,mid,pid)
    review = batch(client,pid,mid)
    barrier = Barrier(2)
    body = {"request_id":uid(), **choices(review)}
    def submit():
        barrier.wait(timeout=5)
        return data(client.post(f"{API}/project-reviews/{review['id']}:resolve", json=body))
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(submit) for _ in range(2)]
        first, second = [f.result(timeout=10) for f in futures]
    assert first == second and revisions(client,pid) == 1
    assert len(data(client.get(f"{PROJECTS}/{pid}/history"))) == 2
