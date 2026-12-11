"""使用新编研发和设备运维会议，从原文、归属建议到撤回均通过公开 API。"""

import pytest

from conftest import BASE, PROJECTS, choice, cloud, data, err, gen, uid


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
        choices.append(choice(row["minutes_item_id"], row["project_id"], action,
                              target=row["target_" + kind + "_id"], **patch))
    body = dict(request_id=uid(), allocations=choices, expected_minutes_revision=result["minutes_revision"],
                expected_allocation_revision=result["allocation_revision"])
    return data(c.post(f"{BASE}/{mid}/allocations:confirm", json=body))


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
                row = dict(minutes_item_id=item["id"], project_id=chosen["id"])
                if chosen["tasks"]:
                    (task,) = chosen["tasks"]
                    assert task["title"] == subject and task["status"] == "todo"
                    row.update(target_action="update_task", target_task_id=task["id"],
                               proposed_payload={"status": "done", "progress_note": item["content"]})
                elif item["item_type"] == "action_item":
                    row.update(target_action="create_task", proposed_payload={"title": subject})
                else:
                    row.update(target_action="create_conclusion", proposed_payload={"content": item["content"]})
                decisions.append(row)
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
        prompt = calls[-1][0]["content"]
        assert "先逐一比对该项目的 conclusions 和 tasks" in prompt
        assert "优先选择 update_conclusion" in prompt and "优先选择 update_task" in prompt


def test_model_reconfirms_task_and_conclusion_without_field_changes(client, config, monkeypatch):
    pid = data(client.post(PROJECTS, json={"name": "测量复核"}))["id"]
    url = f"{PROJECTS}/{pid}"
    task = data(client.post(url + "/tasks", json={"title": "整理标定记录", "owner": "任枫", "progress_note": "正在复核"}))
    conclusion = data(client.post(url + "/conclusions", json={"content": "采用双探头记录", "note": "沿用现行规程"}))
    mid, _ = minutes(client, "复核会", "2027-05-06T10:00", "任枫：我负责整理标定记录。\n顾朗：会议决定采用双探头记录。")

    def answer(ctx, _):
        rows = []
        for item in ctx["items"]:
            kind = "task" if item["item_type"] == "action_item" else "conclusion"
            target, = ctx["projects"][0][kind + "s"]
            rows.append({"minutes_item_id": item["id"], "project_id": pid, "target_action": "update_" + kind,
                         "target_" + kind + "_id": target["id"], "proposed_payload": {}})
        return {"allocations": rows}

    calls = cloud(monkeypatch, config, answer)
    suggestions = suggest(client, mid)
    rows = {r["target_action"]: r for r in suggestions["allocations"]}
    assert len(calls) == 1 and set(rows) == {"update_task", "update_conclusion"}
    assert "proposed_payload 必须为 {}" in calls[0][0]["content"] and "禁止将确认行为" in calls[0][0]["content"]
    assert all(r["proposed_payload"] == {} for r in rows.values())
    accept(client, mid, suggestions)
    for kind, original, fields in (("task", task, ("title", "owner", "progress_note", "status")),
                                   ("conclusion", conclusion, ("content", "note"))):
        current, = data(client.get(url + "/" + kind + "s"))
        assert current["id"] == original["id"] and all(current[f] == original[f] for f in fields)
        assert current["last_source_minutes_item_id"] == rows["update_" + kind]["minutes_item_id"]
        assert current["last_source_refs"] and current["last_source_meeting_id"] == mid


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
    def model(ctx, _):
        row = dict(minutes_item_id=ctx["items"][0]["id"], proposed_new_project_name=name, draft_key="metrology",
                   target_action="create_conclusion", proposed_payload={"content": text})
        return {"allocations": [row]}

    cloud(monkeypatch, config, model)
    (rec,) = suggest(client, mid)["allocations"]
    assert rec["proposed_new_project_name"] == (name if explicit else None)
    assert rec["draft_key"] == ("metrology" if explicit else None)
    assert rec["target_action"] == ("create_conclusion" if explicit else None)
    assert not data(client.get(PROJECTS))


def test_opening_names_ground_separate_drafts_and_grouped_confirm(client, config, monkeypatch):
    names = {"trace": "冷链运输温度追溯", "tank": "北区储罐壁厚复测"}
    invented = "厂区自动采样升级"
    raw = (
        "顾朗：本场有两个独立项目，分别是冷链运输温度追溯和北区储罐壁厚复测。\n"
        "任枫：会议决定温度追溯采用双探头记录。\n"
        "林溯：会议决定温度追溯沿用批次号。\n"
        "顾朗：我负责整理温度追溯的采集清单。\n"
        "程安：我负责整理壁厚复测的测点清单。\n"
        "许宁：我负责分发例会通知。"
    )
    # 标题和已替换的旧正文包含第三个名称，均不能为本版会议的建议背书。
    mid = data(client.post(BASE, json={"title": invented, "meeting_datetime": "2027-05-04T14:10",
                                      "raw_text": f"顾朗：先讨论{invented}。"}))["id"]
    data(client.post(f"{BASE}/{mid}/documents", json={"raw_text": raw}))
    saved = data(gen(client, mid))
    cards = saved["conclusions"] + saved["action_items"]
    assert len(cards) == 5
    assert all(name not in item["content"] and all(name not in r["quote"] for r in item["source_refs"])
               for name in names.values() for item in cards)

    def model(ctx, _):
        assert ctx["transcript"] == raw
        rows = []
        for item in ctx["items"]:
            key = next((key for key, short in (("trace", "温度追溯"), ("tank", "壁厚复测"))
                        if short in item["content"]), "other")
            action = "create_task" if item["item_type"] == "action_item" else "create_conclusion"
            rows.append(dict(minutes_item_id=item["id"], draft_key=key,
                             proposed_new_project_name=names.get(key, invented), target_action=action))
        return {"allocations": rows}

    calls = cloud(monkeypatch, config, model)
    result = suggest(client, mid)
    rows = result["allocations"]
    assert sorted(r["draft_key"] for r in rows if r["draft_key"]) == ["tank", "trace", "trace", "trace"]
    assert all(r["proposed_new_project_name"] == names.get(r["draft_key"]) for r in rows)
    unsupported, = [r for r in rows if "分发" in r["content"]]
    assert (unsupported["draft_key"], unsupported["target_action"], unsupported["status"]) == (None, None, "unassigned")
    assert len(calls) == 1 and not data(client.get(PROJECTS))

    # 同组的结论和行动项都提交 assign_new，new_projects 中每组只声明一次。
    body = dict(request_id=uid(), expected_minutes_revision=result["minutes_revision"],
                expected_allocation_revision=result["allocation_revision"],
                new_projects=[dict(draft_key=k, name=v) for k, v in names.items()],
                allocations=[dict(minutes_item_id=r["minutes_item_id"], decision="assign_new",
                                  draft_key=r["draft_key"], target_action=r["target_action"]) for r in rows if r["draft_key"]])
    endpoint = f"{BASE}/{mid}/allocations:confirm"
    written = data(client.post(endpoint, json=body))
    assert data(client.post(endpoint, json=body)) == written
    projects = data(client.get(PROJECTS))
    assert sorted(p["name"] for p in projects) == sorted(names.values())
    for p in projects:
        expected = [r for r in rows if r["proposed_new_project_name"] == p["name"]]
        assert {r["minutes_item_id"] for r in written["allocations"] if r["applied_project_id"] == p["id"]} == {
            r["minutes_item_id"] for r in expected}
        for group, field, action in (("tasks", "title", "create_task"), ("conclusions", "content", "create_conclusion")):
            ledger = data(client.get(f"{PROJECTS}/{p['id']}/{group}"))
            assert sorted(e[field] for e in ledger) == sorted(r["content"] for r in expected if r["target_action"] == action)


def test_unique_names_for_projects_renames_and_drafts(client):
    existing = data(client.post(PROJECTS, json={"name": " Straße "}))["id"]
    other = data(client.post(PROJECTS, json={"name": "第二组"}))["id"]
    err(client.post(PROJECTS, json={"name": " STRASSE "}), 409, 40905)
    err(client.patch(f"{PROJECTS}/{other}", json={"name": "strasse"}), 409, 40905)
    assert data(client.patch(f"{PROJECTS}/{existing}", json={"name": "straße"}))["name"] == "straße"
    mid, saved = minutes(client, "分组登记", "2027-05-05T09:00",
                         "任枫：我负责整理测量记录。\n顾朗：会议决定采用双探头记录。")
    task, = saved["action_items"]
    conclusion, = saved["conclusions"]
    body = dict(request_id=uid(), expected_minutes_revision=saved["revision_no"], expected_allocation_revision=0,
                allocations=[dict(minutes_item_id=task["id"], decision="assign_new", draft_key="first"),
                             dict(minutes_item_id=conclusion["id"], decision="assign_new", draft_key="second")],
                new_projects=[dict(draft_key="first", name=" ATLAS "), dict(draft_key="second", name="atlas")])
    url = f"{BASE}/{mid}/allocations"
    err(client.post(url + ":confirm", json=body), 409, 40905)
    body["new_projects"][1]["name"] = "STRASSE"
    err(client.post(url + ":confirm", json=body), 409, 40905)
    assert data(client.get(url))["allocation_revision"] == 0 and len(data(client.get(PROJECTS))) == 2
    data(client.delete(f"{PROJECTS}/{existing}"))
    result = data(client.post(url + ":confirm", json=body))
    assert len({r["applied_project_id"] for r in result["allocations"]}) == 2


def test_measurements_and_negation_are_grounded_without_industry_vocabulary():
    from app.services.datetime_parser import comparable, numbers_supported
    from app.services.transcript import loses_negation

    source = "参考电势为二十七毫伏，维持此值。"
    assert numbers_supported(comparable("参考电势为27毫伏"), comparable(source))
    assert not numbers_supported(comparable("参考电势为29毫伏"), comparable(source))
    assert loses_negation("启用自校正", "不启用自校正")
    assert loses_negation("烧结复材", "未烧结复材")
