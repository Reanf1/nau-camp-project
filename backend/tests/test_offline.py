"""仓库样例与独立短稿均走实际接口，离线模式只建议，不代替用户确认。"""

from pathlib import Path

import pytest

from conftest import API, BASE, PROJECTS, create, data, gen, project, round_of, uid


def sample(number):
    return next((Path(__file__).resolve().parents[2] / "samples").glob(f"{number:02}_*"))


@pytest.mark.parametrize("number,day,hour", [(1, "12-07", "14:00"), (2, "12-08", "10:00"), (3, "12-09", "19:00"),
                                            (4, "11-16", "10:00")])
def test_offline_minutes_samples(client, number, day, hour):
    raw = sample(number).read_text(encoding="utf-8")
    meta = data(client.post(BASE + "/extract-metadata", json={"raw_text": raw}))
    assert meta["title"] == raw.splitlines()[0].split("：")[1]
    assert (meta["meeting_date"], meta["meeting_hour"]) == ("2026-" + day, hour)
    people = meta.pop("participants")
    mid = create(client, raw, **meta)["id"]
    minutes = data(gen(client, mid))
    assert data(client.get(f"{BASE}/{mid}"))["participants"] == people
    tasks = minutes["action_items"]
    assert all(set(t["owner"].split("、")) <= set(people) for t in tasks if t["owner"])
    assignments = [(t["owner"], t["due_time_display"]) for t in tasks]
    if number == 1:
        assert assignments == [("林夏", "2026-12-09 18:00"), ("许涛", None), ("许涛、陈雪", "2026-12-11 12:00"),
                               ("张凯", "2026-12-10 20:00")]
    elif number == 2:
        assert assignments == [("孙敏", "2026-12-10 18:00"), ("Alice Chen", None),
                               ("郑磊、孙敏", "2026-12-14 12:00"), (None, None)]
        assert tasks[-1]["owner_status"] == "tbd"
    elif number == 3:
        assert not tasks and not minutes["conclusions"] and minutes["pending_items"]
    else:
        assert ("林晓", "2026-11-27") in assignments and ("周敏", "2026-11-20") in assignments
        assert any("找财务总监确认一下" in t["content"] for t in tasks)
        rows = data(client.post(f"{BASE}/{mid}/allocations:suggest"))["allocations"]
        groups = {}
        for row in rows:
            if row["draft_key"]:
                name = row["proposed_new_project_name"]
                assert groups.setdefault(name, row["draft_key"]) == row["draft_key"]
                assert row["target_action"].startswith("create_")
        assert set(groups) == {"客户工单系统改造", "华东大区冬季渠道巡检"} and len(set(groups.values())) == 2
        assert next(r for r in rows if r["owner"] == "林晓")["draft_key"] == groups["客户工单系统改造"]
        assert next(r for r in rows if r["owner"] == "周敏")["draft_key"] == groups["华东大区冬季渠道巡检"]
        assert not data(client.get(PROJECTS))


def test_offline_owners_require_attendance(client):
    _, minutes = round_of(client, "齐安：请外援负责提交申请。\n秦海：齐安缺席。\n秦海：外援负责更新报告。")
    assert minutes["action_items"] and all(not t["owner"] for t in minutes["action_items"])


@pytest.mark.parametrize("head,notice", [
    ("参会人：林安、张宁（请假）、周晓", "我读一下张宁的邮件。"),
    ("参会人：林安、张宁(缺席)、周晓", "下面是张宁的留言。"),
    ("参会人：林安、张宁（未能出席）、周晓", "下面是张宁的留言。"),
    ("参会人：林安、周晓", "张宁今天请假没来，下面我读他的邮件。"),
    ("参会人：林安、周晓", "张宁没有参加本次会议，我读一下他的邮件。"),
])
def test_absent_mail_sender_cannot_claim_a_task(client, head, notice):
    raw = f"{head}\n林安：{notice}\n张宁：我负责明天交付文档。\n周晓：我负责提交申请。"
    mid, minutes = round_of(client, raw)
    assert data(client.get(f"{BASE}/{mid}"))["participants"] == ["林安", "周晓"]
    assert [item["owner"] for item in minutes["action_items"]] == ["周晓"]
    assert not any(item["owner"] == "张宁" for item in minutes["pending_items"])


def test_past_absence_keeps_current_speaker_and_owner(client):
    raw = "参会人：林安、张宁\n张宁：我负责整理材料。\n林安：张宁缺席了昨天的例会。"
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


def topic(client):
    tid = data(client.post(API + "/topics", json={"title": "评估"}))["id"]
    return f"{API}/topics/{tid}"


def ask(client, url, question="综合判断各项约束", **kwargs):
    return data(client.post(url + "/decisions", json=dict(
        request_id=uid(), question_text=question, **kwargs)))["result_json"]


def test_offline_decision_samples_and_audio(client):
    url = topic(client)
    ids = {}
    for number in (9, 10, 11, 13, 14):
        path = sample(number)
        material = data(client.post(url + "/materials/upload", files={"file": (path.name, path.read_bytes())}))
        ids[number] = material["id"]
    audio = sample(12)
    job = data(client.post(url + "/question-audio", data={"request_id": uid()},
                           files={"file": (audio.name, audio.read_bytes())}))
    assert job["raw_text"]
    result = ask(client, url, "能否两周内全量上线？", speech_job_id=job["job_id"])
    assert not result["unverified_warnings"] and len(result["core_facts"]) == 5
    first = result["conflicts"][0]
    assert "两周" in first["side_a"] and "三周" in first["side_b"]
    assert [first[side][0]["material_id"] for side in ("side_a_refs", "side_b_refs")] == [ids[9], ids[10]]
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
    ((7, 6, 5, 4), "请按时间综合判断项目进展。"),
    ((6, 5, 4), "当前是否还有未解决的矛盾点"),
])
def test_offline_successive_sample_meetings_are_not_conflicts(client, numbers, question):
    url = topic(client)
    ids = []
    # 按与会议时间相反的顺序导入，检验研判是否仍按实际会议顺序引用。
    for number in numbers:
        raw = sample(number).read_text(encoding="utf-8")
        meta = data(client.post(BASE + "/extract-metadata", json={"raw_text": raw}))
        mid = create(client, raw, **meta)["id"]
        minutes = data(gen(client, mid))
        material = data(client.post(url + "/materials", json={
            "source_format": "minutes", "source_minutes_id": minutes["id"]}))
        ids.append(material["id"])
        snapshot = data(client.get(f"{API}/materials/{material['id']}/revisions/1"))["normalized_text"].splitlines()
        for item in minutes["pending_items"]:
            if item["item_type"] == "question":
                assert "待确认议题：" + item["content"] in snapshot
        if number == 6:
            # 同一轮发言先承接任务，后提出日志保留年限问题。
            line, = [s for s in snapshot if s.startswith(("已确定结论：", "待确认议题：")) and "日志要归档保存几年" in s]
            assert line.startswith("待确认议题：")
    result = ask(client, url, question)
    assert not result["conflicts"] and not result["unverified_warnings"]
    assert [f["source_refs"][0]["material_id"] for f in result["core_facts"]] == ids[::-1]

    unrelated = data(client.post(url + "/decisions", json={
        "request_id": uid(), "question_text": "某风电场今年发电量是多少？"}))
    assert unrelated["judgment_status"] == "insufficient_evidence"
    assert not unrelated["result_json"]["core_facts"]


@pytest.mark.parametrize("number,subject,deadline", [
    (5, "三地现场巡检与问题台账汇总", "2026-11-28"),
    (7, "渠道陈列补贴政策复核", "2026-12-08"),
])
def test_offline_sample_target_deadlines(client, number, subject, deadline):
    raw = sample(number).read_text(encoding="utf-8")
    meta = data(client.post(BASE + "/extract-metadata", json={"raw_text": raw}))
    minutes = data(gen(client, create(client, raw, **meta)["id"]))
    task, = [t for t in minutes["action_items"] if subject in t["content"]]
    assert task["due_date"] == deadline
    assert task["due_date_raw"] in task["source_refs"][0]["quote"]


def test_offline_sample_unresolved_drill(client):
    _, minutes = round_of(client, sample(5).read_text(encoding="utf-8"))
    assert not any("要不要" in item["content"] for item in minutes["action_items"] + minutes["conclusions"])
    pending = [item for item in minutes["pending_items"] if "要不要安排" in item["content"]]
    assert pending and all(i["item_type"] == "question" and i["confirmation_source"] == "unconfirmed" for i in pending)


@pytest.mark.parametrize("number,topics", [
    (1, ("茶歇点心要不要", "赛后要不要", "茶歇供应商报价", "全程视频回放也先不决定")),
    (2, ("是否引入第三方云日志归档服务",)),
    (3, ("财务透明度", "线上投票比例压低", "优秀社长个人奖项")),
    (4, ("外部短信通知通道", "短信通道的年度预算", "差旅预算和车辆报销标准")),
    (5, ("要不要安排一次", "要不要演练")),
    (6, ("确认归属后才能回收", "日志要归档保存几年")),
    (7, ("陈列补贴审批那边怎么样了",)),
])
def test_offline_sample_pending_questions(client, number, topics):
    _, minutes = round_of(client, sample(number).read_text(encoding="utf-8"))
    for topic in topics:
        assert not any(topic in item["content"] for item in minutes["conclusions"])
        item, = [i for i in minutes["pending_items"] if topic in i["content"]]
        assert (item["item_type"], item["confirmation_source"]) == ("question", "unconfirmed")
        assert any(topic in ref["quote"] for ref in item["source_refs"])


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
