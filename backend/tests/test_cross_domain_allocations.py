"""使用新编研发和设备运维会议，从原文、归属建议到撤回均通过公开 API。"""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.projects import MeetingItemAllocation
from conftest import BASE, data, gen
from test_stage2_projects import PROJECTS, cloud


def minutes(c, title, clock, raw):
    m = data(c.post(BASE, json={"title": title, "meeting_datetime": clock, "raw_text": raw}))
    return m["id"], data(gen(c, m["id"]))


def suggest(c, mid):
    return data(c.post(f"{BASE}/{mid}/allocations:suggest"))


def accept(c, mid, result, *, task_title=None):
    """模拟用户确认本次建议，明确提交目标、字段和并发版本。"""
    choices = []
    for row in result["allocations"]:
        action = row["target_action"]
        kind = action.split("_")[1]
        patch = row["proposed_payload"].copy()
        if task_title and action == "create_task":
            patch["title"] = task_title
        choice = dict(
            minutes_item_id=row["minutes_item_id"],
            decision="assign_existing",
            project_id=row["project_id"],
            target_action=action,
            **{kind + "_payload": patch},
        )
        if action.startswith("update_"):
            choice["target_" + kind + "_id"] = row["target_" + kind + "_id"]
        choices.append(choice)
    return data(
        c.post(
            f"{BASE}/{mid}/allocations:confirm",
            json={
                "request_id": str(uuid4()),
                "allocations": choices,
                "expected_minutes_revision": result["minutes_revision"],
                "expected_allocation_revision": result["allocation_revision"],
            },
        )
    )


@pytest.mark.parametrize("use_model", [False, True], ids=["maintenance-offline", "release-model-protocol"])
def test_cross_domain_meeting_lifecycle(client, config, monkeypatch, use_model):
    if use_model:
        name, description = "存储驱动演进", "保持历史版本的读写接口兼容"
        subject = "兼容矩阵校验"
        plan = "安禾：我负责核验老版本的读写调用。\n林溯：会议决定采用双写过渡。"
        outcome = "林溯：会议确认旧版调用均已验证通过。"
    else:
        name, description = "遥测授时改造", "复核遥测链路的时间基准"
        subject = "时钟偏差复核"
        plan = "安禾：我负责遥测授时改造的时钟偏差复核。\n林溯：会议决定遥测授时改造采用双时基。"
        outcome = "林溯：会议确认时钟偏差复核已完成。"
    pid = data(client.post(PROJECTS, json={"name": name, "description": description}))["id"]
    other = data(client.post(PROJECTS, json={"name": "冷链运力调度", "description": "协调运输车辆"}))["id"]
    # 先建较晚的验收会，日期顺序与数据库 ID 顺序相反。
    b, bm = minutes(client, "验收复查", "2027-03-12T08:16", outcome)
    a, am = minutes(client, "技术会商", "2027-03-11T19:43", plan)
    assert len(am["action_items"]) == len(am["conclusions"]) == len(bm["conclusions"]) == 1
    assert am["action_items"][0]["owner"] == "安禾" and not bm["action_items"]
    if use_model:

        def answer(ctx, _):
            # 替换模型网络传输，检查送入模型的语义线索和真实台账，不自行注入实体 ID。
            projects = {p["name"]: p for p in ctx["projects"]}
            chosen = projects[name]
            assert chosen["description"] == description and projects["冷链运力调度"]["id"] == other
            decisions = []
            for item in ctx["items"]:
                assert item["quotes"] and any(q in plan + outcome for q in item["quotes"])
                if chosen["tasks"]:
                    (task,) = chosen["tasks"]
                    assert task["title"] == subject and task["status"] == "todo"
                    decisions.append(
                        dict(
                            minutes_item_id=item["id"],
                            project_id=chosen["id"],
                            target_action="update_task",
                            target_task_id=task["id"],
                            proposed_payload={"status": "done", "progress_note": item["content"]},
                        )
                    )
                elif item["item_type"] == "action_item":
                    decisions.append(
                        dict(
                            minutes_item_id=item["id"],
                            project_id=chosen["id"],
                            target_action="create_task",
                            proposed_payload={"title": subject},
                        )
                    )
                else:
                    decisions.append(
                        dict(
                            minutes_item_id=item["id"],
                            project_id=chosen["id"],
                            target_action="create_conclusion",
                            proposed_payload={"content": item["content"]},
                        )
                    )
            return {"allocations": decisions}

        calls = cloud(monkeypatch, config, answer)
    first = suggest(client, a)
    assert {r["project_id"] for r in first["allocations"]} == {pid}
    assert {r["target_action"] for r in first["allocations"]} == {"create_task", "create_conclusion"}
    base = f"{PROJECTS}/{pid}"
    assert not data(client.get(base + "/tasks")) and not data(client.get(base))["meetings"]
    accept(client, a, first, task_title=subject)
    (task,) = data(client.get(base + "/tasks"))
    assert task["title"] == subject and task["status"] == "todo"
    assert data(client.get(base + "/conclusions"))[0]["content"] == am["conclusions"][0]["content"]
    earlier = data(client.get(f"{BASE}/{a}/project-progress"))
    assert earlier["before_meeting"]["tasks"] == []
    second = suggest(client, b)
    (rec,) = second["allocations"]
    assert (rec["project_id"], rec["target_action"], rec["target_task_id"]) == (pid, "update_task", task["id"])
    assert (
        rec["proposed_payload"]["status"] == "done" and data(client.get(base + "/tasks"))[0]["status"] == "todo"
    )
    accept(client, b, second)
    later = data(client.get(f"{BASE}/{b}/project-progress"))
    (before,) = later["before_meeting"]["tasks"]
    assert before["status"] == "todo" and [e["meeting_id"] for e in before["steps"]] == [a]
    (change,) = later["current_meeting_changes"]["task_changes"]
    assert change["after_snapshot"]["status"] == "done" and change["source_item_type"] == "conclusion"
    (ref,) = change["source_refs"]
    assert ref["meeting_id"] == b and ref["quote"] in outcome
    assert data(client.get(f"{BASE}/{a}/project-progress")) == earlier
    data(client.delete(f"{BASE}/{b}"))
    (restored,) = data(client.get(base + "/tasks"))
    assert (restored["id"], restored["status"], restored["last_source_meeting_id"]) == (task["id"], "todo", a)
    event = data(client.get(base + "/history"))[0]
    assert event["action"] == "delete_meeting" and event["affected_items"][0]["disposition"] == "reverted"
    assert data(client.get(f"{BASE}/{b}/documents/{ref['document_id']}"))["is_deleted"]
    if use_model:
        assert len(calls) == 2


def test_offline_abstains_on_lexical_overlap_and_ambiguous_links(client):
    pids = [data(client.post(PROJECTS, json={"name": name}))["id"] for name in ("井泵寿命评估", "低温密封验证")]
    data(client.post(f"{PROJECTS}/{pids[0]}/tasks", json={"title": "核验密封圈寿命"}))
    mid, _ = minutes(client, "低温密封验证", "2027-04-16T14:07", "任枫：我负责核验质谱原始文件。")

    def row():
        return suggest(client, mid)["allocations"][0]

    def empty(rec):
        assert rec["allocation_status"] == "unassigned"
        assert rec["project_id"] is rec["proposed_new_project_name"] is rec["draft_key"] is None
        assert rec["target_action"] is rec["target_task_id"] is rec["target_conclusion_id"] is None
        assert rec["proposed_payload"] == {}

    empty(row())
    data(client.post(f"{PROJECTS}/{pids[1]}/meetings", json={"meeting_id": mid}))
    assert row()["project_id"] == pids[1]
    data(client.post(f"{PROJECTS}/{pids[0]}/meetings", json={"meeting_id": mid}))
    empty(row())
    assert len(data(client.get(PROJECTS))) == 2


@pytest.mark.parametrize("explicit", [False, True], ids=["unsupported-name", "named-independent-work"])
def test_model_new_project_requires_a_sourced_name(client, config, monkeypatch, explicit):
    name = "脉冲计量溯源"
    text = "会议决定独立启动脉冲计量溯源项目。" if explicit else "会议决定维持现用规程。"
    mid, _ = minutes(client, name, "2027-05-03T11:04", "顾朗：" + text)
    cloud(
        monkeypatch,
        config,
        lambda ctx, n: {
            "allocations": [
                dict(
                    minutes_item_id=ctx["items"][0]["id"],
                    proposed_new_project_name=name,
                    draft_key="metrology",
                    target_action="create_conclusion",
                    proposed_payload={"content": text},
                )
            ]
        },
    )
    (rec,) = suggest(client, mid)["allocations"]
    assert rec["proposed_new_project_name"] == (name if explicit else None)
    assert rec["draft_key"] == ("metrology" if explicit else None)
    assert rec["target_action"] == ("create_conclusion" if explicit else None)
    assert not data(client.get(PROJECTS))


def test_get_ignores_persisted_recommendation_on_confirmed_row(client):
    pid = data(client.post(PROJECTS, json={"name": "窑炉余热回收"}))["id"]
    mid, _ = minutes(client, "工艺评审", "2027-05-06T12:25", "童川：我负责窑炉余热回收的旁路核验。")
    (saved,) = accept(client, mid, suggest(client, mid))["allocations"]
    with client.app.state.db.write() as session:
        row = session.scalar(select(MeetingItemAllocation).filter_by(meeting_id=mid))
        # 模拟升级前写进数据库、现已过时的模型推荐。
        row.suggestion = {
            **saved,
            "project_id": None,
            "proposed_new_project_name": "已撤销的研究方向",
            "draft_key": "obsolete",
        }
    (actual,) = data(client.get(f"{BASE}/{mid}/allocations"))["allocations"]
    assert actual["suggestion"] is None and actual["project_id"] == pid
    assert (
        actual["target_task_id"] == saved["applied_task_id"]
        and actual["proposed_payload"] == saved["proposed_payload"]
    )


def test_measurements_and_negation_are_grounded_without_industry_vocabulary():
    from app.services.datetime_parser import comparable, numbers_supported
    from app.services.transcript import loses_negation

    source = "参考电势为二十七毫伏，维持此值。"
    assert numbers_supported(comparable("参考电势为27毫伏"), comparable(source))
    assert not numbers_supported(comparable("参考电势为29毫伏"), comparable(source))
    assert loses_negation("启用自校正", "不启用自校正")
    assert loses_negation("烧结复材", "未烧结复材")
