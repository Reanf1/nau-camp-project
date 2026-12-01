"""重放百炼返回的分工与摘要，核对真实口语、跨栏归属和高亮出处。"""
from datetime import date

import pytest

from app.schemas.llm import Candidate, Claim, Extraction, Quote
from app.services import llm_client
from app.services.transcript import prepare
from app.services.verifier import Grounder, verify
from conftest import create, data, gen


TRANSCRIPT = """陈晨：今天主要讨论冬季校园技术分享会的场地、嘉宾邀请和海报宣传安排。先定一下场地，我们一致决定优先申请报告厅，规模先按60人准备。
赵宁：好的，报告厅这边我来确认，明天下午五点前给结果。
陈晨：没问题，赵宁你明天下午五点前确认一下报告厅。
李航：嘉宾这边我可以联系张老师，问问她愿不愿意来做主题分享。
陈晨：可以，你负责联系。至少确认她有没有意向以及时间方不方便。
王悦：海报我这边可以先出一版初稿。另外我提议现场加个抽奖环节活跃气氛。
陈晨：那你先出个初稿，周五中午十二点前发群里。记住，场地和嘉宾没确定之前，海报不要对外发布。至于抽奖的事，今天先不定，下次再讨论。大家本周五下午三点原地再碰一次。"""
DAY = date(2026, 12, 1)
VENUE = "赵宁确认报告厅，明天下午五点前给结果。"
INVITE = "李航联系张老师，确认她是否愿意做主题分享以及时间是否方便。"
REUNION = "本周五下午三点原地再碰一次"


def quote(index, text=None):
    # 模型经常只引用发言正文，不带人名冒号。
    return Quote(quote=text or TRANSCRIPT.splitlines()[index].split("：", 1)[1], segment_index=index)


def item(kind, content, evidence, owner=None, due=None):
    return Candidate(item_type=kind, content=content, evidence=evidence, owner=owner,
                     owner_status="explicit" if owner else "unmentioned", confidence=96,
                     due_date_raw=due, due_date_status="explicit" if due else "unmentioned")


@pytest.mark.parametrize("content,owner,indices,due,display", [
    (INVITE, "李航", [3, 4], None, None),
    (VENUE, "赵宁", [1, 2], "明天下午五点前", "2026-12-02 17:00"),
    (VENUE, "赵宁", [2], "明天下午五点前", "2026-12-02 17:00"),
])
def test_real_dialogue_owner_and_support(content, owner, indices, due, display):
    text, _, segments = prepare(TRANSCRIPT, 1000)
    candidate = item("action_item", content, [quote(i) for i in indices], owner, due)
    _, _, (saved,) = verify(Extraction(summary=[], items=[candidate]), Grounder(1, text, segments), DAY)
    assert (saved["owner"], saved["owner_status"], saved["confirmation_source"], saved["evidence_status"]) == (
        owner, "explicit", "ai_confirmed", "verified")
    assert saved["content"] == content and saved["due_time_display"] == display
    assert [r["segment_index"] for r in saved["source_refs"]] == ([3, 4] if owner == "李航" else [1, 2])


def test_real_summary_classifies_each_clause_and_preserves_its_sources(client, monkeypatch):
    hall = "会议决定优先申请报告厅并按60人规模准备"
    poster = "王悦先出海报初稿"
    restriction = "场地嘉宾未定前不得对外发布"
    undecided = "抽奖环节暂不定"
    invite = "李航联系张老师确认分享意向和时间"
    hall_ref = quote(0, "我们一致决定优先申请报告厅，规模先按60人准备。")
    poster_refs = [quote(5, "海报我这边可以先出一版初稿。"), quote(6, "那你先出个初稿，周五中午十二点前发群里。")]
    limit_ref = quote(6, "场地和嘉宾没确定之前，海报不要对外发布。")
    prize_ref = quote(6, "至于抽奖的事，今天先不定，下次再讨论。")
    later_ref = quote(6, "大家" + REUNION + "。")
    result = Extraction(items=[
        item("conclusion", hall, [hall_ref]), item("conclusion", REUNION, [later_ref]),
        item("action_item", VENUE, [quote(1), quote(2)], "赵宁", "明天下午五点前"),
        item("action_item", INVITE, [quote(3), quote(4)], "李航"),
        item("action_item", poster, poster_refs, "王悦"),
        item("question", undecided, [prize_ref])],
        summary=[
            Claim(content=f"核心结论概况：{hall}，赵宁负责确认报告厅，李航负责联系张老师确认意向和时间，{poster}且{restriction}，{undecided}。",
                  evidence=[hall_ref, quote(2), quote(3), quote(4), *poster_refs, limit_ref, prize_ref]),
            # 百炼将李航的概括引到了王悦的拍板处，并将已拍板的复会安排放进待办。
            Claim(content="主要待办概况："+invite+"。", evidence=poster_refs),
            Claim(content="行动待办："+REUNION+"。", evidence=[later_ref])])
    monkeypatch.setattr(llm_client, "extract", lambda *_: result)
    mid = create(client, TRANSCRIPT, meeting_date=DAY.isoformat())["id"]
    minutes = data(gen(client, mid))
    assert [t["owner"] for t in minutes["action_items"]] == ["赵宁", "李航", "王悦"]
    lines = minutes["summary"].splitlines()
    core, tasks, other = (next(line.split("：", 1)[1] for line in lines if line.startswith(k))
                          for k in ("核心结论", "行动待办", "其他重要信息"))
    assert hall in core and REUNION in core
    assert all(word not in core for word in ("赵宁", "李航", "王悦", "不得", "抽奖"))
    assert all(tasks.count(n) == 1 for n in ("赵宁", "李航", "王悦"))
    assert REUNION not in tasks and "王悦李航" not in minutes["summary"]
    assert restriction in other and undecided in other
    assert minutes["summary"].count(REUNION) == 1
    anchors = {a: {r["segment_index"] for r in minutes["summary_source_refs"] if a in r["anchor_texts"]}
               for r in minutes["summary_source_refs"] for a in r["anchor_texts"]}
    assert anchors[hall] == {0} and anchors[REUNION] == {6}
    assert anchors[restriction] == anchors[undecided] == {6}
    assert anchors[invite] == {3, 4}
    assert all(a in minutes["summary"] and "且" not in a for a in anchors)


def test_wrong_citation_cannot_assign_another_speakers_task():
    text, _, spans = prepare(TRANSCRIPT, 1000)
    poster = item("action_item", "王悦先出海报初稿", [
        quote(5, "海报我这边可以先出一版初稿。"), quote(6, "那你先出个初稿，周五中午十二点前发群里。")], "王悦")
    summary, refs, _ = verify(Extraction(items=[poster], summary=[
        Claim(content="主要待办概况：李航联系张老师确认分享意向和时间。", evidence=poster.evidence)]),
        Grounder(1, text, spans), DAY)
    tasks = next(line for line in summary.splitlines() if line.startswith("行动待办"))
    assert tasks.endswith("：王悦先出海报初稿。") and "王悦李航" not in summary
    assert not any("李航" in a for ref in refs for a in ref["anchor_texts"])


def test_other_known_participant_prevents_subject_prefix():
    from app.services.verifier import action_subject

    # 李航作为已知参会人出现在概括中，保持原有语序。
    assert action_subject("李航联系张老师", {"owner":"王悦", "owner_status":"explicit"}, {"王悦", "李航"}) == "李航联系张老师"


def test_named_confirmation_cannot_accept_another_volunteer():
    source = "李航：我在找会议室。\n主持：没问题，赵宁你明天下午五点前确认一下报告厅。"
    text, _, spans = prepare(source, 1000)
    clue = Quote(quote=spans[1].text, segment_index=1)
    candidates = [item("action_item", "确认报告厅", [clue], n) for n in ("赵宁", "李航")]
    metadata = {"participants":["赵宁","李航"], "title":"筹备会", "meeting_date":"2026-12-01","meeting_hour":"09:00"}
    _, _, (saved, wrong) = verify(Extraction(summary={}, items=candidates), Grounder(1, text, spans), DAY, metadata)
    assert saved["owner"] == "赵宁" and saved["confirmation_source"] == "ai_confirmed"
    assert wrong["owner"] is None and wrong["confirmation_source"] == "unconfirmed"


@pytest.mark.parametrize("claim,source,expected", [
    ("确认她是否愿意", "确认她愿不愿意", True), ("确认时间是否方便", "确认时间方不方便", True),
    ("确认她是否有意向", "确认她有没有意向", True), ("她愿意参加", "她不愿意参加", False),
    ("联系三位确认时间是否方便", "联系两位确认时间方不方便", False),
    ("联系张老师确认她是否方便", "不要联系张老师确认她是否方便", False),
])
def test_spoken_question_keeps_quantities_and_negation(claim, source, expected):
    from app.services.verifier import supported

    assert supported(claim, [source]) is expected


def test_followup_keeps_invitation_requirements_and_excludes_another_assignment():
    text, _, spans = prepare(TRANSCRIPT, 1000)
    candidate = item("action_item", INVITE, [quote(3), quote(4)], "李航")
    _, _, (saved,) = verify(Extraction(summary={}, items=[candidate]), Grounder(1, text, spans), DAY)
    assert saved["owner"] == "李航" and "时间方不方便" in saved["source_refs"][-1]["quote"]


POSTER_OFFER = "我这边可以先做海报，但是场地没定，海报下面那一块就没法写。嘉宾介绍也还没有。"
POSTER_REPLY = "你先出初稿，活动名称、时间和主题可以放进去，场地和嘉宾暂时留占位。周四下午六点前发群里，我们先看整体效果。场地和嘉宾没确定之前，海报不要对外发布。"
FORM_OFFER = "还没有。我可以一起做报名表，先收姓名、学院、年级和联系方式，再问一下想了解什么。周五中午十二点前把表单做出来。"
FORM_REPLY = "可以，但联系方式只收一种就够了，手机号或者微信选一个，不要收太多。表单发布之前，我们一起检查一下。"
FORM_ADDITION = "这个可以加，设置成“没有基础、用过一点、做过小项目”三个选项，大家比较容易填。"


@pytest.mark.parametrize("cite_offer", [True, False])
def test_poster_offer_with_unresolved_venue_keeps_deadline_and_limit(cite_offer):
    text, _, spans = prepare(f"王悦：{POSTER_OFFER}\n陈晨：{POSTER_REPLY}", 1000)
    refs = [Quote(quote=POSTER_REPLY, segment_index=1)]
    if cite_offer:
        refs.insert(0, Quote(quote=POSTER_OFFER, segment_index=0))
    content = "王悦负责出海报初稿，活动名称、时间和主题放入，场地和嘉宾留占位，周四下午六点前发群里；场地和嘉宾未定前不对外发布。"
    candidate = item("action_item", content, refs, "王悦", "周四下午六点前")
    _, _, (saved,) = verify(Extraction(summary=[], items=[candidate]), Grounder(1, text, spans), DAY)
    assert (saved["owner"], saved["owner_status"], saved["confirmation_source"], saved["due_time_display"]) == (
        "王悦", "explicit", "ai_confirmed", "2026-12-03 18:00")
    assert saved["content"] == content and [r["segment_index"] for r in saved["source_refs"]] == [0, 1]


def test_form_offer_recovers_next_approval_and_offered_deadline():
    text, _, spans = prepare(f"赵宁：{FORM_OFFER}\n陈晨：{FORM_REPLY}\n李航：要不要问一下代码基础？\n赵宁：{FORM_ADDITION}", 1000)
    content = "赵宁负责制作报名表，收集姓名、学院、年级和一种联系方式，并加入代码基础三选项问题，周五中午十二点前完成。"
    candidate = item("action_item", content, [Quote(quote=FORM_OFFER, segment_index=0),
                     Quote(quote=FORM_ADDITION, segment_index=3)], "赵宁", "周五中午十二点前")
    _, _, (saved,) = verify(Extraction(summary=[], items=[candidate]), Grounder(1, text, spans), DAY)
    assert (saved["owner"], saved["owner_status"], saved["confirmation_source"], saved["due_time_display"]) == (
        "赵宁", "explicit", "ai_confirmed", "2026-12-04 12:00")
    refs = saved["source_refs"]
    assert [r["segment_index"] for r in refs] == [0, 1, 3]
    assert "联系方式只收一种" in refs[1]["quote"]
    assert all(text[r["char_start"]:r["char_end"]] == r["quote"] for r in refs)


@pytest.mark.parametrize("reply", ["可以，但今天先不定。", "暂不定。", "可以。不过报名表不用做了。", "可以，你负责做海报。",
                                  "可以，王悦负责制作报名表。", "可以，但由王悦制作报名表。"])
def test_forward_approval_cannot_override_veto_or_change_of_task(reply):
    text, _, spans = prepare(f"赵宁：我可以一起做报名表。\n陈晨：{reply}", 1000)
    candidate = item("action_item", "赵宁负责制作报名表", [Quote(quote=spans[0].text, segment_index=0)], "赵宁")
    _, _, (saved,) = verify(Extraction(summary=[], items=[candidate]), Grounder(1, text, spans), DAY)
    assert (saved["owner"], saved["confirmation_source"]) == (None, "unconfirmed")


@pytest.mark.parametrize("claim", ["陈晨：会议已决定设备测试时间及负责人。", "设备测试时间及负责人待场地确定后再安排。"])
def test_downgraded_question_keeps_concise_issue_and_separate_verbatim_source(client, monkeypatch, claim):
    raw = "陈晨：对，设备测试需要做，但现在场地没定，今天先不定测试时间。谁来负责，我们等场地确认后再安排。"
    candidate = item("conclusion", claim, [Quote(quote=raw, segment_index=0)])
    monkeypatch.setattr(llm_client, "extract", lambda *_: Extraction(summary=[], items=[candidate]))
    minutes = data(gen(client, create(client, raw)["id"]))
    question, = minutes["pending_items"]
    assert question["item_type"] == "question" and not minutes["conclusions"]
    assert question["content"] in ("设备测试时间及负责人。", "设备测试时间及负责人待场地确定后再安排。")
    assert question["source_refs"][0]["quote"] == raw


def test_mock_question_is_objective_and_concise(client):
    raw = "王悦：我提议现场加个抽奖环节，今天先不定。"
    minutes = data(gen(client, create(client, raw)["id"]))
    question, = minutes["pending_items"]
    assert "抽奖" in question["content"] and "我提议" not in question["content"] and "：" not in question["content"]
    assert "暂不定" in question["content"] or "是否" in question["content"]


@pytest.mark.parametrize("distance,expected", [(1, True), (2, True), (3, True), (4, False)])
def test_forward_check_only_uses_three_following_turns(distance, expected):
    filler = ["主持：记录已打开。", "王悦：材料已收到。"] + ["李航：资料齐全。"]
    raw = "\n".join(["赵宁：我可以做报名表。", *filler[:distance-1], "陈晨：没问题。"])
    text, _, spans = prepare(raw, 1000)
    candidate = item("action_item", "制作报名表", [Quote(quote=spans[0].text, segment_index=0)], "赵宁")
    _, _, (saved,) = verify(Extraction(summary=[], items=[candidate]), Grounder(1,text,spans), DAY)
    assert (saved["confirmation_source"] == "ai_confirmed") is expected
    assert [r["segment_index"] for r in saved["source_refs"]] == ([0, distance] if expected else [0])


def test_mock_device_questions_keep_only_pending_objects(client):
    raw = "陈晨：对，设备测试需要做，但现在场地没定，今天先不定测试时间。谁来负责，我们等场地确认后再安排。"
    minutes = data(gen(client, create(client, raw)["id"]))
    assert {q["content"].rstrip("。") for q in minutes["pending_items"]} == {"测试时间待定", "负责人待场地确认后再安排"}
    assert not minutes["action_items"]


@pytest.mark.parametrize("delivery,display", [
    ("周四下午六点前发群里。", "2026-12-03 18:00"), ("周四下午六点前提交预算。", None)])
def test_directive_deadline_requires_delivery_evidence(delivery, display):
    raw = "王悦：我可以做海报，但是场地没定。\n陈晨：你先出初稿。" + delivery
    text, _, spans = prepare(raw, 1000)
    candidate = item("action_item", "王悦负责出海报初稿", [Quote(quote="你先出初稿。" + (delivery if display else ""), segment_index=1)],
                     "王悦", "周四下午六点前")
    _, _, (saved,) = verify(Extraction(summary=[], items=[candidate]), Grounder(1, text, spans), DAY)
    assert saved["due_time_display"] == display
    assert [r["segment_index"] for r in saved["source_refs"]] == [0, 1]
    assert saved["source_refs"][1]["quote"] == "你先出初稿。" + (delivery if display else "")
    assert saved["confirmation_source"] == ("ai_confirmed" if display else "unconfirmed")
