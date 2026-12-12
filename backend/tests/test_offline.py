"""仓库样例与独立短稿均走实际接口，离线模式只建议，不代替用户确认。"""

from pathlib import Path
import re

import pytest

from conftest import API, BASE, PROJECTS, apply, choice, confirm_body, create, data, gen, project, round_of, uid


def sample(number):
    return next((Path(__file__).resolve().parents[2] / "samples").glob(f"{number:02}_*"))


def sample_meeting(client, number):
    path = sample(number)
    if path.suffix == ".docx":
        files = {"file": (path.name, path.read_bytes())}
        doc = data(client.post(BASE + "/parse-document", files=files))
        assert doc["filename"] == path.name and doc["char_count"] == len(doc["raw_text"])
        raw = doc["raw_text"]
        meta = data(client.post(BASE + "/extract-metadata", files=files))
        people = meta.pop("participants")
        mid = data(client.post(BASE, data=meta, files=files))["id"]
        assert data(client.get(f"{BASE}/{mid}/document"))["raw_text"] == raw
    else:
        raw = path.read_text(encoding="utf-8")
        meta = data(client.post(BASE + "/extract-metadata", json={"raw_text": raw}))
        people = meta.pop("participants")
        mid = create(client, raw, **meta)["id"]
    title, stamp, roster = raw.splitlines()[:3]
    assert meta["title"] == title.partition("：")[2]
    year, month, day, hour, minute = map(int, re.findall(r"\d+", stamp))
    assert meta["meeting_date"] == f"{year}-{month:02}-{day:02}" and meta["meeting_hour"] == f"{hour:02}:{minute:02}"
    # 以样例抬头和实际发言交叉核对，往次请假者本次有署名，本次请假者没有。
    names = [part.partition("（")[0] for part in roster.partition("：")[2].split("、")]
    assert people == [name for name in names if "\n" + name + "：" in raw]
    minutes = data(gen(client, mid))
    assert data(client.get(f"{BASE}/{mid}"))["participants"] == people
    for task in minutes["action_items"]:
        if task["owner"]:
            assert set(task["owner"].split("、")) <= set(people)
        if task["due_date_raw"]:
            assert any(task["due_date_raw"] in r["quote"] for r in task["source_refs"])
    return mid, minutes, people


@pytest.mark.parametrize("number", [1, 2, 3, 4])
def test_offline_minutes_samples(client, number):
    _, minutes, people = sample_meeting(client, number)
    tasks = minutes["action_items"]
    assignments = [(t["owner"], t["due_time_display"]) for t in tasks]
    if number == 1:
        assert all("初步定在" not in r["content"] for r in minutes["conclusions"])
        assert assignments == [(people[3], "2026-12-10 18:00"), (people[4], "2026-12-11 17:00"),
                               (people[1], "2026-12-08 12:00"), (people[2] + "、" + people[1], "2026-12-15 18:00"),
                               (people[4], "2026-12-16 12:00"), (people[2], "2026-12-22")]
    elif number == 2:
        assert len(people) == 4 and people[1].isascii()
        assert assignments == [(people[3], "2026-12-09 18:00"), (people[1], None),
                               (people[2], "2026-12-11 12:00"), (None, "2026-12-10")]
        assert tasks[-1]["owner_status"] == "tbd"
        assert len(minutes["conclusions"]) == 2
    elif number == 3:
        assert not tasks and not minutes["conclusions"] and minutes["pending_items"]
    else:
        assert assignments == [(people[2], "2026-12-10 18:00"), (people[1], "2026-12-14 17:00"),
                               (people[3], "2026-12-17 12:00"), ("、".join(people[2:]), "2026-12-16 18:00")]
        assert len(minutes["conclusions"]) == 2


@pytest.mark.parametrize("text", [
    "昨天 18:15 完成设备巡查后，机房温度恢复正常。",
    "原定是下周四完成验收。",
    "目前完成度约为八成，按原计划周五交付。",
    "当前整体完成度百分之七十。",
    "如果对账已经完成，就可以关账。",
    "库存核查尚未完成。",
    "安全复核没有按期完成。",
    "设备校验是否已完成还待确认。",
    "上一班只留了一张便签。",
    "现场仅提交了两份登记表。",
])
def test_offline_history_does_not_create_new_work_or_decisions(client, text):
    _, minutes = round_of(client, "李华：" + text)
    assert not minutes["action_items"] and not minutes["conclusions"]


@pytest.mark.parametrize("qualifier", ["初步定", "暂定", "拟定", "原定"])
def test_offline_only_final_schedule_is_a_decision(client, qualifier):
    _, minutes = round_of(client, f"李华：展览{qualifier}在周三。开幕时间最终定在周五。")
    decision, = minutes["conclusions"]
    assert "周五" in decision["content"]


@pytest.mark.parametrize("report", [
    "新馆布展目前还在进行中。",
    "票务核对完成度为 75%。",
    "报销清单已经提交。",
    "我负责的消防检查已经在上周五按时完成。",
    "各区展台布置均已完成。",
])
def test_offline_progress_is_sourced_and_keeps_next_commitment(client, report):
    _, minutes = round_of(client, f"李华：{report}我负责周五前完成场地复核。")
    fact, = minutes["conclusions"]
    assert fact["confirmation_source"] == "ai_confirmed" and report in fact["source_refs"][0]["quote"]
    task, = minutes["action_items"]
    assert task["owner"] == "李华" and task["due_date"] == "2026-12-04"


def test_offline_progress_before_commitment_keeps_assignment(client):
    _, minutes = round_of(client, "李华：盘点目前正在进行中，我负责周五前完成复核。")
    task, = minutes["action_items"]
    assert task["owner"] == "李华" and task["due_date"] == "2026-12-04"


def test_offline_background_keeps_current_assignments(client):
    _, minutes = round_of(client, "李华：展板的说明文字还需要和设计组核对。下次布展只开放两个入口。\n"
                          "吴静：我负责明天完成说明文字复核。\n"
                          "李华：原定周二完成验收，现改到周五前完成。需要核对预约名单。")
    decision, = minutes["conclusions"]
    assert "只开放两个入口" in decision["content"]
    review, revised, unassigned = minutes["action_items"]
    assert (review["owner"], review["due_date"]) == ("吴静", "2026-12-01")
    assert revised["due_date"] == "2026-12-04"
    assert "核对预约名单" in unassigned["content"] and unassigned["owner"] is None


def test_sample_meeting_recording_review_and_playback(client):
    audio = sample(5)
    job = data(client.post(API + "/speech/transcribe", data={"request_id": uid()},
                           files={"file": (audio.name, audio.read_bytes())}))
    assert job["status"] == "pending_review" and job["raw_segments_json"] and job["raw_text"]
    base = f"{API}/speech/jobs/{job['id']}"
    assert client.get(base + "/audio").content == audio.read_bytes()
    # 模拟转写不识别录音语义，以演练说明中的四轮核听稿作人工校对。
    guide = (audio.parent / "README.md").read_text(encoding="utf-8").split(audio.name, 1)[1]
    title = re.search(r"主题为「(.+?)」", guide)[1]
    proof = guide.split("```text", 1)[1].split("```", 1)[0].strip()
    assert len(proof.splitlines()) == 4
    mid = create(client, proof, title=title, speech_job_id=job["id"], meeting_date="2026-12-16", meeting_hour="09:00")["id"]
    saved = data(client.get(base))
    assert saved["status"] == "confirmed" and saved["meeting_id"] == mid
    minutes = data(gen(client, mid))
    assert minutes["document_id"] == saved["confirmed_document_id"] and saved["final_text"] == proof
    assert not data(client.get(f"{BASE}/{mid}"))["participants"]
    report, manual = minutes["action_items"]
    assert report["owner"] is manual["owner"] is None
    assert report["due_time_display"] == "2026-12-18 18:00" and manual["due_time_display"] == "2026-12-17 12:00"
    assert report["due_date_raw"] in report["source_refs"][0]["quote"]
    assert any("本周五晚上十点" in i["content"] for i in minutes["conclusions"])
    pid = project(client, title.removesuffix("收尾会"))
    rows = data(client.post(f"{BASE}/{mid}/allocations:suggest"))["allocations"]
    assert rows and all(not r["draft_key"] and r["project_id"] in (None, pid) for r in rows)


@pytest.mark.parametrize("destination", ["项目群", "项目渠道", "项目负责人", "平台公告栏"])
def test_offline_destination_is_not_a_project(client, destination):
    mid, _ = round_of(client, f"吴静：我负责整理会议清单，明天发到{destination}。")
    row, = data(client.post(f"{BASE}/{mid}/allocations:suggest"))["allocations"]
    assert row["draft_key"] is row["proposed_new_project_name"] is row["project_id"] is None
    assert row["status"] == "unassigned"


def test_same_deadline_is_not_same_work(client):
    _, minutes = round_of(client, "陈文：李华，你负责周五前提交清单。\n李华：好的，周五前我负责整理发票。\n陈文：两件都要做。")
    first, second = minutes["action_items"]
    assert first["owner"] == second["owner"] == "李华" and first["due_date"] == second["due_date"] == "2026-12-04"
    assert "清单" in first["content"] and "发票" in second["content"]


def test_repeated_commitment_and_conditional_cancellation(client):
    _, minutes = round_of(client, "陈文：李华，你负责周五前提交清单。\n李华：好的，周五前我负责提交清单。"
                          "\n李华：如果明天还下雨，活动就正式取消。\n周涛：还要看气象台的通知。")
    assert len(minutes["action_items"]) == 1 and not minutes["conclusions"]
    assert any("取消" in i["content"] for i in minutes["pending_items"])


def test_offline_owners_require_attendance(client):
    _, minutes = round_of(client, "齐安：请外援负责提交申请。\n秦海：齐安缺席。\n秦海：外援负责更新报告。")
    assert minutes["action_items"] and all(not t["owner"] for t in minutes["action_items"])


@pytest.mark.parametrize("head,notice", [
    ("参会人：林安、张宁（请假）、周晓", "我读一下张宁的邮件。"),
    ("参会人：林安、张宁(缺席)、周晓", "下面是张宁的留言。"),
    ("参会人：林安、张宁（未能出席）、周晓", "下面是张宁的留言。"),
    ("参会人：林安、周晓", "张宁今天请假没来，下面我读他的邮件。"),
    ("参会人：林安、张宁、周晓", "张宁今天请假没来，下面我读他的邮件。"),
    ("参会人：林安、张宁、周晓\n缺席人员：张宁", "下面读邮件。"),
    ("", "我代读张宁发来的邮件。"),
    ("参会人：林安、周晓", "张宁没有参加本次会议，我读一下他的邮件。"),
])
def test_absent_mail_sender_cannot_claim_a_task(client, head, notice):
    raw = f"{head}\n林安：{notice}\n张宁：我负责明天交付文档。\n周晓：我负责提交申请。"
    assert data(client.post(BASE + "/extract-metadata", json={"raw_text": raw}))["participants"] == ["林安", "周晓"]
    mid, minutes = round_of(client, raw)
    assert data(client.get(f"{BASE}/{mid}"))["participants"] == ["林安", "周晓"]
    assert [item["owner"] for item in minutes["action_items"]] == ["周晓"]
    assert not any(item["owner"] == "张宁" for item in minutes["pending_items"])


@pytest.mark.parametrize("note", ["", "（上次请假）", "（昨日缺席）"])
def test_past_absence_keeps_current_speaker_and_owner(client, note):
    raw = f"参会人：林安、张宁{note}\n张宁：我负责整理材料。\n林安：张宁缺席了昨天的例会。"
    mid, minutes = round_of(client, raw)
    assert data(client.get(f"{BASE}/{mid}"))["participants"] == ["林安", "张宁"]
    task, = minutes["action_items"]
    assert (task["owner"], task["owner_status"]) == ("张宁", "explicit")


@pytest.mark.parametrize("label,expected", [("《星海观测》", "星海观测"), ("“年度盘点”", "年度盘点"),
                                           ("财务审计", "财务审计"), ("仓储系统改造", "仓储系统改造")])
def test_offline_new_project_reuses_sourced_name(client, label, expected):
    project(client, "其他工作")
    mid, _ = round_of(client, f"许云：会议决定启动{label}。\n赵瑞：我负责{label}的验收。")
    rows = data(client.post(f"{BASE}/{mid}/allocations:suggest"))["allocations"]
    assert len(rows) == 2 and {r["proposed_new_project_name"] for r in rows} == {expected}
    key, = {r["draft_key"] for r in rows}
    assert key and len(data(client.get(PROJECTS))) == 1


def test_offline_sequential_project_changes(client):
    """从实际建议选出分工和有出处的进展，人工确认立项、延期、完成和取消。"""
    def suggest(number):
        mid, _, _ = sample_meeting(client, number)
        rows = data(client.post(f"{BASE}/{mid}/allocations:suggest"))["allocations"]
        return mid, rows

    def dated(rows, day):
        row, = [r for r in rows if r["due_date"] == day and r["item_type"] == "action_item"]
        return row

    def report(rows, phrase):
        row, = [r for r in rows if phrase in r["content"]]
        assert row["item_type"] == "conclusion" and phrase in row["source_refs"][0]["quote"]
        return row["minutes_item_id"]

    def create_tasks(mid, rows):
        drafts, choices = {}, []
        for row in rows:
            assert row["target_action"] == "create_task"
            if key := row["draft_key"]:
                name = row["proposed_new_project_name"]
                assert name and drafts.setdefault(key, name) == name
                destination = dict(decision="assign_new", draft_key=key)
            else:
                destination = dict(decision="assign_existing", project_id=row["project_id"])
            choices.append(dict(**destination, minutes_item_id=row["minutes_item_id"], target_action="create_task",
                                task_payload=row["proposed_payload"]))
        body = confirm_body(client, mid, *choices)
        body["new_projects"] = [dict(draft_key=k, name=v) for k, v in drafts.items()]
        result = data(client.post(f"{BASE}/{mid}/allocations:confirm", json=body))
        return {r["minutes_item_id"]: r["applied_task_id"] for r in result["allocations"]}

    mid, rows = suggest(6)
    tasks = [r for r in rows if r["due_date"]]
    groups = {r["draft_key"] for r in rows if r["draft_key"]}
    assert len(groups) == 2 and len(tasks) == 6 and not data(client.get(PROJECTS))
    # 两组各三项，同一人跨组负责，不能按姓名把任务并入一个项目。
    first = dated(tasks, "2026-11-27")
    second = dated(tasks, "2026-11-18")
    assert first["owner"] == second["owner"] and first["draft_key"] != second["draft_key"]
    assert all(sum(r["draft_key"] == k for r in tasks) == 3 for k in groups)
    original = create_tasks(mid, tasks)
    projects = {p["name"]: p["id"] for p in data(client.get(PROJECTS))}
    assert len(projects) == 2
    pid = projects[first["proposed_new_project_name"]]
    engine = original[dated(tasks, "2026-11-25")["minutes_item_id"]]

    mid, rows = suggest(7)
    assert not any(r["item_type"] == "action_item" and r["content"].startswith("原定") for r in rows)
    report(rows, "圆满完成")
    report(rows, "按时上线完成")
    progress = report(rows, "完成度")
    apply(client, mid, choice(progress, pid, "update_task", target=engine, status="in_progress"))
    updated = next(t for t in data(client.get(f"{PROJECTS}/{pid}/tasks")) if t["id"] == engine)
    assert updated["status"] == "in_progress" and updated["last_source_minutes_item_id"] == progress
    site = dated(rows, "2026-12-04")
    audit = dated(rows, "2026-11-28")
    assert site["project_id"] == projects[second["proposed_new_project_name"]]
    assert audit["draft_key"] and audit["draft_key"] not in groups
    ids = create_tasks(mid, [site, audit])
    tid = ids[site["minutes_item_id"]]
    projects = {p["name"]: p["id"] for p in data(client.get(PROJECTS))}
    assert len(projects) == 3

    mid, rows = suggest(8)
    report(rows, "按期完成")
    report(rows, "收尾验证中")
    delayed = dated(rows, "2026-12-08")
    drill = dated(rows, "2026-12-07")
    assert delayed["project_id"] == site["project_id"]
    assert drill["project_id"] == projects[audit["proposed_new_project_name"]]
    apply(client, mid,
          choice(report(rows, "已经全部完成并通过"), pid, "update_task", target=engine, status="done"),
          choice(delayed["minutes_item_id"], site["project_id"], "update_task",
                 target=tid, due_date=delayed["due_date"], due_date_raw=delayed["due_date_raw"]))
    assert next(t for t in data(client.get(f"{PROJECTS}/{pid}/tasks")) if t["id"] == engine)["status"] == "done"
    site_tasks = data(client.get(f"{PROJECTS}/{site['project_id']}/tasks"))
    assert next(t for t in site_tasks if t["id"] == tid)["due_date"] == delayed["due_date"]
    target = create_tasks(mid, [drill])[drill["minutes_item_id"]]

    mid, rows = suggest(9)
    report(rows, "按期上线验证完成")
    report(rows, "全部切换完成")
    completed = report(rows, "今天全部完成")
    cancelled, = [r for r in rows if r["target_task_id"] == target]
    assert cancelled["target_action"] == "update_task" and cancelled["project_id"] == drill["project_id"]
    assert cancelled["proposed_payload"]["status"] == "cancelled"
    apply(client, mid,
          choice(completed, site["project_id"], "update_task", target=tid, status="done"),
          choice(cancelled["minutes_item_id"], drill["project_id"], "update_task",
                 target=target, **cancelled["proposed_payload"]))
    finished = next(t for t in data(client.get(f"{PROJECTS}/{site['project_id']}/tasks")) if t["id"] == tid)
    assert finished["status"] == "done" and finished["due_date"] == delayed["due_date"]
    assert finished["last_source_minutes_item_id"] == completed and finished["last_source_refs"]
    ledger = data(client.get(f"{PROJECTS}/{drill['project_id']}/tasks"))
    assert next(t for t in ledger if t["id"] == target)["status"] == "cancelled"
    assert len(ledger) == 2 and len(data(client.get(PROJECTS))) == 3


def topic(client):
    tid = data(client.post(API + "/topics", json={"title": "评估"}))["id"]
    return f"{API}/topics/{tid}"


def ask(client, url, question="综合判断各项约束", **kwargs):
    return data(client.post(url + "/decisions", json=dict(
        request_id=uid(), question_text=question, **kwargs)))["result_json"]


def test_offline_decision_samples_and_audio(client):
    url = topic(client)
    ids = {}
    question = "能否在两周内全量上线？"
    for number in range(10, 15):
        path = sample(number)
        material = data(client.post(url + "/materials/upload", files={"file": (path.name, path.read_bytes())}))
        ids[number] = material["id"]
        if number == 12:
            partial = ask(client, url, question)
        if path.suffix == ".xlsx":
            text = data(client.get(f"{API}/materials/{material['id']}/revisions/1"))["normalized_text"]
            assert "80.0%" in text and "82.4% | 15 | 16.5" in text
    audio = sample(15)
    job = data(client.post(url + "/question-audio", data={"request_id": uid()},
                           files={"file": (audio.name, audio.read_bytes())}))
    assert job["raw_text"]
    result = ask(client, url, question, speech_job_id=job["job_id"])
    assert not result["unverified_warnings"] and len(result["core_facts"]) == 5
    for response in (partial, result):
        conflict, = response["conflicts"]
        assert "两周" in conflict["side_a"] and "三周" in conflict["side_b"]
        assert [conflict[side][0]["material_id"] for side in ("side_a_refs", "side_b_refs")] == [ids[10], ids[11]]
    assert not any(f["text"].startswith(("#", "- 文档类型", "记录日期", "- 更新日期")) for f in result["core_facts"])


def test_offline_snapshots_follow_meeting_time(client):
    url = topic(client)
    ids = {}
    for day in (3, 1, 2):
        mid = create(client, f"秦海：会议决定采用第{day}版。", title=f"第{day}次例会", meeting_date=f"2026-12-0{day}")["id"]
        minutes = data(gen(client, mid))
        ids[day] = data(client.post(url + "/materials", json={
            "source_format": "minutes", "source_minutes_id": minutes["id"]}))["id"]
    result = ask(client, url)
    assert not result["conflicts"]
    assert [f["source_refs"][0]["material_id"] for f in result["core_facts"]] == [ids[1], ids[2], ids[3]]
    assert all("版" in f["text"] for f in result["core_facts"])


@pytest.mark.parametrize("left,right", [("最长工期为十天。", "最短工期为十二天。"), ("必须启用备份。", "严禁启用备份。")])
def test_offline_hard_constraints(client, left, right):
    url = topic(client)
    for i, text in enumerate((left, right, "复核已经完成。")):
        data(client.post(url + "/materials", json={"title": str(i), "text": f"# 说明{i}\n更新日期：2026-11-0{i+1}\n{text}"}))
    conflict, = ask(client, url)["conflicts"]
    assert (conflict["side_a"], conflict["side_b"]) == (left, right)


@pytest.mark.parametrize("numbers,question", [
    ((9, 8, 7, 6), "请按时间综合判断项目进展。"),
    ((8, 7, 6), "当前是否还有未解决的矛盾点"),
])
def test_offline_successive_sample_meetings_are_not_conflicts(client, numbers, question):
    url = topic(client)
    ids = []
    # 按与会议时间相反的顺序导入，检验研判是否仍按实际会议顺序引用。
    for number in numbers:
        _, minutes, _ = sample_meeting(client, number)
        material = data(client.post(url + "/materials", json={
            "source_format": "minutes", "source_minutes_id": minutes["id"]}))
        ids.append(material["id"])
        snapshot = data(client.get(f"{API}/materials/{material['id']}/revisions/1"))["normalized_text"].splitlines()
        for item in minutes["pending_items"]:
            if item["item_type"] == "question":
                assert "待确认议题：" + item["content"] in snapshot
        if number == 8:
            unresolved = [s for s in snapshot if s.startswith(("已确定结论：", "待确认议题：")) and "还没给" in s]
            assert unresolved and all(s.startswith("待确认议题：") for s in unresolved)
    result = ask(client, url, question)
    assert not result["conflicts"] and not result["unverified_warnings"]
    assert [f["source_refs"][0]["material_id"] for f in result["core_facts"]] == ids[::-1]

    unrelated = data(client.post(url + "/decisions", json={
        "request_id": uid(), "question_text": "某风电场今年发电量是多少？"}))
    assert unrelated["judgment_status"] == "insufficient_evidence"
    assert not unrelated["result_json"]["core_facts"]


@pytest.mark.parametrize("number,deadline", [(7, "2026-11-28"), (8, "2026-12-08")])
def test_offline_sample_target_deadlines(client, number, deadline):
    _, minutes, _ = sample_meeting(client, number)
    task, = [t for t in minutes["action_items"] if t["due_date"] == deadline]
    quote = task["source_refs"][0]["quote"]
    assert task["due_date_raw"] in quote and len(re.findall(r"\d+\s*月\s*\d+\s*日", quote)) >= 2


def test_offline_sample_unresolved_drill(client):
    _, minutes, _ = sample_meeting(client, 7)
    assert not any("要不要" in item["content"] for item in minutes["action_items"] + minutes["conclusions"])
    pending = [item for item in minutes["pending_items"] if "要不要" in item["content"]]
    assert pending and all(i["item_type"] == "question" and i["confirmation_source"] == "unconfirmed" for i in pending)


@pytest.mark.parametrize("number", [1, 2, 3, 4, 6, 7, 8, 9])
def test_offline_sample_pending_questions(client, number):
    mid, minutes, _ = sample_meeting(client, number)
    raw = data(client.get(f"{BASE}/{mid}/document"))["raw_text"]
    # 从原文挑出明确疑问和待确认句，逐一验证归类及可回查的原文证据。
    questions = [s.strip() for s in re.split(r"[。！？\n]", raw)
                 if any(w in s for w in ("要不要", "待确认", "先不定", "先不拍板", "不作决定"))]
    assert questions
    for sentence in questions:
        body = sentence.split("：", 1)[-1]
        assert not any(body in i["content"] for i in minutes["action_items"] + minutes["conclusions"])
        assert any(i["item_type"] == "question" and i["confirmation_source"] == "unconfirmed"
                   and any(body in ref["quote"] for ref in i["source_refs"]) for i in minutes["pending_items"])


@pytest.mark.parametrize("reverse", [False, True])
def test_offline_bounds_keep_both_sources(client, reverse):
    url = topic(client)
    limits = ["甲项目最短工期为五天。", "甲项目最长工期为十天。"]
    lines = ["\n".join(limits[::-1] if reverse else limits), "甲项目最短工期为十二天。", "已申请复核。"]
    ids = [data(client.post(url + "/materials", json={"title": str(i), "text": line}))["id"]
           for i, line in enumerate(lines)]
    conflict, = ask(client, url)["conflicts"]
    for side, source, quote in (("side_a", ids[0], limits[1]), ("side_b", ids[1], lines[1])):
        ref, = conflict[side + "_refs"]
        assert ref["material_id"] == source and ref["quote"] == conflict[side] == quote


def test_offline_independent_project_durations(client):
    url = topic(client)
    for i, text in enumerate(("甲项目最长工期为十天。", "乙项目最短工期为十二天。", "两个项目互相独立。")):
        data(client.post(url + "/materials", json={"title": str(i), "text": text}))
    assert not ask(client, url)["conflicts"]


def test_offline_compares_only_same_stage_durations(client):
    url = topic(client)
    lines = ["第一阶段最长工期为三天。", "第二阶段最短工期为八天。", "第 2 阶段最长工期为六天。"]
    for i, text in enumerate(lines):
        data(client.post(url + "/materials", json={"title": str(i), "text": text}))
    conflict, = ask(client, url)["conflicts"]
    assert [conflict[key][0]["quote"] for key in ("side_a_refs", "side_b_refs")] == lines[1:]


@pytest.mark.parametrize("clause", [
    "要不要安排复核？", "是否需要安排验收。", "安排培训的事项待商议。", "安排复查的时间先不决定。",
    "场地方案待确认。", "主办方还没给最终答复。", "对接方式尚未确定。", "费用分摊先挂着。",
    "开放时间待定。", "报价暂不决定。", "名单未确认。", "预算需要财务确认后才能生效。",
])
def test_offline_unresolved_action_is_pending(client, clause):
    _, minutes = round_of(client, "吴彦：" + clause)
    assert not minutes["action_items"] and not minutes["conclusions"]
    item, = minutes["pending_items"]
    assert (item["item_type"], item["confirmation_source"]) == ("question", "unconfirmed")


def test_offline_confirmation_task_and_decision_keep_their_types(client):
    _, minutes = round_of(client, "吴彦：经讨论确认采用线上评审。场地还没批，我明天找行政确认一下。")
    conclusion, = minutes["conclusions"]
    task, = minutes["action_items"]
    assert "确认采用" in conclusion["content"] and conclusion["confirmation_source"] == "ai_confirmed"
    assert "确认一下" in task["content"] and task["owner"] == "吴彦"
    assert task["confirmation_source"] == "ai_confirmed"


@pytest.mark.parametrize("clause,day", [
    ("11 月 24 日启动整理，11 月 28 日之前提交。", "2026-11-28"),
    ("原定12月4日前完成，顺延至12月8日。", "2026-12-08"),
    ("12月3日开始整理，截止日期为12月9日。", "2026-12-09"),
    ("12月1日启动，12月2日完成。", "2026-12-02"),
    ("12月1日启动，12月2日提交。", "2026-12-02"),
    ("12月6日前提交，12月9日开会。", "2026-12-06"),
    ("原定12月4日提交，改到12月7日。", "2026-12-07"),
    ("整理台账，原截止日期为12月4日，延至12月8日。", "2026-12-08"),
])
def test_offline_deadline_follows_target_phrase(client, clause, day):
    _, minutes = round_of(client, "吴彦：我负责" + clause)
    task, = minutes["action_items"]
    assert task["due_date"] == day
