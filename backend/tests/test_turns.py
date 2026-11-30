"""发言段、摘要和跨轮认领回归。所有坐标都按 Unicode 码点验证。"""
from datetime import date

import pytest

from app.schemas.llm import Candidate, Claim, Extraction, Quote
from app.services import llm_client
from app.services.transcript import prepare
from app.services.verifier import Grounder, verify
from conftest import BASE, create, data, gen


def test_dialogue_turns_headers_and_plain_text(client):
    headers = ["第一场会议：活动筹备。", "会议时间：2026-12-01。", "会议形式：线上。", "会议主题：分享会。", "地点：学校。", "背景：期末。"]
    turn = "A：先看报名。还有海报。𠮷😀\nA：另外准备预算。\n周五提交。"
    raw = "\n".join([*headers, "以下为对话。请查阅。", turn, "B：收到。", "背景：补充情况。保留整行。", "附注没有发言人。"])
    mid = create(client, raw)["id"]
    doc = data(client.get(f"{BASE}/{mid}/document"))
    segments = doc["segments"]
    assert [(s["text"], s["speaker"]) for s in segments] == [
        *((h, None) for h in headers), ("以下为对话。请查阅。", None), (turn, "A"), ("B：收到。", "B"),
        ("背景：补充情况。保留整行。", None), ("附注没有发言人。", None)]
    for i, segment in enumerate(segments):
        assert segment["segment_index"] == i
        assert doc["normalized_text"][segment["char_start"]:segment["char_end"]] == segment["text"]
    _, _, plain = prepare("同步进展。讨论预算。\n安排后续。", 1000)
    assert [(s.text,s.speaker) for s in plain] == [("同步进展。",None),("讨论预算。",None),("安排后续。",None)]


@pytest.mark.parametrize("quote,level,expected", [
    ("提交𠮷😀报告。", "exact", "提交𠮷😀报告。"),
    ("明天整理预算明细", "normalized", "明天，整理预算明细"),
    ("需要整理一项完整预算报告。", "fuzzy", "需要整理一份完整预算报告。"),
    ("需要整理份完整预算报告。", "fuzzy", "需要整理一份完整预算报告。")])
def test_quote_highlights_only_the_substring_of_a_long_turn(quote, level, expected):
    raw = "陈晨：开始筹备。提交𠮷😀报告。\n明天，整理预算明细。需要整理一份完整预算报告。到此结束。"
    text, _, spans = prepare(raw, 1000)
    assert len(spans) == 1
    ref = Grounder(2, text, spans).match(Quote(quote=quote, segment_index=0))
    assert (ref["match_level"],ref["quote"]) == (level,expected)
    assert text[ref["char_start"]:ref["char_end"]] == expected


def action(content, owner, quotes):
    return Candidate(item_type="action_item", content=content, owner=owner, owner_status="explicit", confidence=96,
                     due_date_raw=None, due_date_status="unmentioned", evidence=quotes)


@pytest.mark.parametrize("person,offer,reply,task,distance,cite_offer", [
    ("李航","我可以一起联系周敏学姐。","可以，你负责联系。","联系周敏学姐",2,True),
    ("赵宁","我来负责确认报告厅。","好，你确认一下报告厅。","确认报告厅",3,False),
    ("王悦","我这边可以先做海报。","那你先出海报初稿。","出海报初稿",6,False),
    ("赵宁","我先做报名表。","行，把表单做出来。","做报名表",5,False),
    ("赵宁","我来做报名表。","好，你把表单做出来。","做报名表",4,True)])
def test_cross_turn_assignments(person, offer, reply, task, distance, cite_offer):
    fillers = [f"{'林欣' if i%2 else '余杰'}：同步其他情况。" for i in range(distance-1)]
    text, _, spans = prepare("\n".join([person+"：先看议程。"+offer, *fillers, "陈晨："+reply]), 1000)
    quotes = [Quote(quote=reply, segment_index=distance)]
    if cite_offer:
        quotes.insert(0, Quote(quote=offer,segment_index=0))
    result = Extraction(summary=[Claim(content=task,evidence=quotes)],items=[action(task,person,quotes)])
    _, _, items = verify(result, Grounder(1,text,spans), date(2026,12,1))
    item, = items
    assert (item["confirmation_source"],item["owner"]) == ("ai_confirmed",person)
    assert [r["segment_index"] for r in item["source_refs"]] == [0,distance]
    assert item["source_refs"][0]["quote"].endswith(offer)
    for ref in item["source_refs"]:
        assert text[ref["char_start"]:ref["char_end"]] == ref["quote"]


@pytest.mark.parametrize("owner,offer,distance", [
    ("李航","我这边可以先做海报。",7), ("王悦","我这边可以先做海报。",3),
    ("李航","我可以整理报名表。",2), ("李航","我可以做海报，不过今天不定。",2)])
def test_unsupported_cross_turn_owner_stays_pending(owner, offer, distance):
    filler = [f"{'余杰' if i%2 else '林欣'}：同步进度。" for i in range(distance-1)]
    text, _, segments = prepare("\n".join(["李航："+offer,*filler,"陈晨：那你先出海报初稿。"]),1000)
    quotes = [Quote(quote="那你先出海报初稿。", segment_index=distance)]
    result = Extraction(summary=[Claim(content="讨论安排。",evidence=quotes)],items=[action("出海报初稿",owner,quotes)])
    _, _, items = verify(result, Grounder(1,text,segments), date(2026,12,1))
    assert items[0]["owner"] is None and items[0]["confirmation_source"] == "unconfirmed"


def test_structured_summary_preserves_paraphrase_counts_and_references(client, monkeypatch):
    mid = create(client,"陈晨：周五举办分享会。海报采用蓝色。\n王悦：我负责出海报初稿。\n李航：茶歇今天不定。")["id"]
    def claim(content, text, idx):
        return Claim(content=content,evidence=[Quote(quote=text,segment_index=idx)])
    decision = claim("海报采用蓝色。","海报采用蓝色。",0)
    question = claim("茶歇今天不定。","茶歇今天不定。",2)
    def item(kind, claim):
        return Candidate(item_type=kind, owner=None,owner_status="unmentioned", due_date_raw=None,
                         due_date_status="unmentioned", **claim.model_dump())
    overview = "团队协调了校园活动的筹备安排。"
    abstract = claim("本次会议主要讨论内容："+overview,"周五举办分享会。",0)
    result = Extraction(summary=[
        claim("会议主题为活动筹备会。\n会议时间为2026年11月30日。","周五举办分享会。",0), abstract, abstract,
        claim("核心结论概况：视觉方案已统一。","海报采用蓝色。",0),
        claim("主要待办概况：将制作999张海报。","我负责出海报初稿。",1),
        claim("其他重要信息：已确定新增茶歇。","茶歇今天不定。",2),
        claim("其他重要信息：找不到依据。","不存在的引文",0),
    ], items=[item("conclusion",decision), item("conclusion",question),
              action("出海报初稿","王悦",[Quote(quote="我负责出海报初稿。",segment_index=1)])])
    monkeypatch.setattr(llm_client,"extract",lambda *_:result)
    minutes = data(gen(client,mid))
    assert minutes["summary"].splitlines() == [
        "会议主题：活动筹备会","会议时间：2026-11-30 15:00","本次会议主要讨论："+overview,
        "核心结论（共 1 项）：视觉方案已统一。","行动待办（共 1 项，另有 1 项待确认）：出海报初稿。","其他重要信息：茶歇今天不定。"]
    assert {r["quote"] for r in minutes["summary_source_refs"]} == {"周五举办分享会。","海报采用蓝色。","我负责出海报初稿。","茶歇今天不定。"}
    url = f"/api/v1/minutes/{minutes['id']}"
    saved = data(client.patch(url,json={"revision_no":1,"items":[{"id":minutes["pending_items"][0]["id"],"confirm":True}]}))
    assert "核心结论（共 2 项）" in saved["summary"] and "另有 0 项待确认" in saved["summary"]
    assert data(client.get(f"{BASE}/{mid}/minutes")) == saved


@pytest.mark.parametrize("content,confirmed", [
    ("2026年12月11日举办分享会",True), ("2027年12月11日举办分享会",False),
    ("2026年12月12日举办分享会",False), ("2026人举办分享会",False),
    ("本周五提交预算",True)])
def test_meeting_year_and_week_synonyms(content, confirmed):
    text, _, spans = prepare("陈晨：12月11日举办分享会。这周五提交预算。",1000)
    quote = "这周五提交预算。" if "周五" in content else "12月11日举办分享会。"
    evidence = [Quote(quote=quote,segment_index=0)]
    item = Candidate(item_type="conclusion",content=content,owner=None,owner_status="unmentioned",
                     due_date_raw=None,due_date_status="unmentioned",evidence=evidence)
    _, _, items = verify(Extraction(summary=[Claim(content=content,evidence=evidence)],items=[item]),
                         Grounder(9,text,spans),date(2026,12,1))
    assert (items[0]["confirmation_source"] == "ai_confirmed") is confirmed


def test_four_assignments_in_one_55_sentence_mock_meeting(client):
    # 用可公开的合成对话覆盖四种分工；四十句连续补充应合并成一段。
    lines = ["陈晨：本次会议讨论分享会筹备。" + "场地在学校。" * 40,
             "李航：我可以联系周敏学姐。", "余杰：嘉宾来自校内。", "陈晨：可以，你负责联系。",
             "赵宁：我来负责确认报告厅。", "余杰：活动面向学生。", "陈晨：好，你确认一下报告厅。",
             "王悦：我这边可以先做海报。", "李航：嘉宾来自学校。", "陈晨：那你先出海报初稿。",
             "赵宁：我先做报名表。", "余杰：活动线上报名。", "陈晨：行，把表单做出来。",
             "陈晨：先按八十人准备，优先申请报告厅。", "王悦：茶歇今天不定。"]
    raw = "\n".join(lines)
    assert raw.count("。") == 55
    mid = create(client,raw)["id"]
    minutes = data(gen(client,mid))
    assert [(i["owner"],i["confirmation_source"]) for i in minutes["action_items"]] == [
        ("李航","ai_confirmed"),("赵宁","ai_confirmed"),("王悦","ai_confirmed"),("赵宁","ai_confirmed")]
    assert all(len(i["source_refs"]) == 2 for i in minutes["action_items"])
    assert len(minutes["conclusions"]) == len(minutes["pending_items"]) == 1
    assert "行动待办（共 4 项，另有 1 项待确认）" in minutes["summary"]


def test_summary_counts_year_and_mixed_polarity():
    text, _, spans = prepare("陈晨：不举办抽奖，优先申请报告厅。",1000)
    quote = Quote(quote=spans[0].text, segment_index=0)
    claims = [Claim(content=content, evidence=[quote]) for content in (
        "本次会议主要讨论内容：团队梳理了2026年的活动组织安排。",
        "核心结论概况：场地筹备形成1项结论。",
        "其他重要信息：决定举办抽奖。", "其他重要信息：预算为1元。")]
    decision = Candidate(item_type="conclusion",content="优先申请报告厅",owner=None,owner_status="unmentioned",
                         due_date_raw=None,due_date_status="unmentioned",evidence=[Quote(quote="优先申请报告厅",segment_index=0)])
    summary, _, _ = verify(Extraction(summary=claims,items=[decision]),Grounder(1,text,spans),date(2026,12,1))
    assert "团队梳理了2026年的活动组织安排" in summary and "场地筹备形成1项结论" in summary
    assert "决定举办抽奖" not in summary and "预算为1元" not in summary


def test_empty_model_summary_and_yearless_deadline():
    from app.services.verifier import resolve_date

    text, _, spans = prepare("会议主题：分享会",1000)
    summary, _, _ = verify(Extraction(summary=[],items=[]),Grounder(1,text,spans),date(2026,12,1))
    assert summary.splitlines() == ["本次会议主要讨论：原文仅提供会议基本信息。",
                                    "核心结论（共 0 项）：暂无已确认结论。","行动待办（共 0 项，另有 0 项待确认）：暂无已确认行动项。"]
    assert resolve_date("12月11日前", date(2026,12,1)) == date(2026,12,11)


def test_recovered_offer_keeps_deadline_from_confirmation():
    text, _, spans = prepare("赵宁：我这边可以先做报名表。\n余杰：活动线上报名。\n陈晨：行，把表单周五中午十二点前做出来。",1000)
    quotes = [Quote(quote="行，把表单周五中午十二点前做出来。", segment_index=2)]
    task = action("做报名表", "赵宁", quotes)
    task.due_date_status, task.due_date_raw = "explicit", "周五中午十二点前"
    _, _, items = verify(Extraction(summary=[],items=[task]),Grounder(1,text,spans),date(2026,12,1))
    item, = items
    assert (item["owner"],item["confirmation_source"],item["due_time_display"]) == ("赵宁","ai_confirmed","2026-12-04 12:00")
