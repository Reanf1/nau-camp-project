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
        "核心结论（共 1 项）：视觉方案已统一。","行动待办（共 1 项，另有 1 项待确认）：王悦出海报初稿。","其他重要信息：茶歇今天不定。"]
    assert {r["quote"] for r in minutes["summary_source_refs"]} == {"周五举办分享会。海报采用蓝色。","我负责出海报初稿。","茶歇今天不定。"}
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


@pytest.mark.parametrize("person,offer,reply,content,deadline", [
    ("李航", "我可以一起联系周敏学姐。", "可以，你负责联系。至少确认她有没有意向以及时间方不方便。",
     "李航负责联系周敏学姐", None),
    ("王悦", "我这边可以先做海报。", "那你先出个初稿，周五中午十二点前发群里。记住，场地和嘉宾没确定之前，海报不要对外发布。",
     "由王悦制作海报初稿", "周五中午十二点前"),
])
@pytest.mark.parametrize("owner_state", ["explicit", "unmentioned", "tbd"])
def test_merged_assignment_recovers_owner_and_keeps_relevant_decision(person, offer, reply, content, deadline, owner_state):
    text, _, spans = prepare(f"{person}：{offer}\n陈晨：其他材料稍后再看。{reply}", 1000)
    evidence = [Quote(quote=spans[1].text, segment_index=1)]
    item = action(content, person if owner_state == "explicit" else None, evidence)
    item.owner_status = owner_state
    if deadline:
        item.due_date_raw, item.due_date_status = deadline, "explicit"
    _, _, (verified,) = verify(Extraction(summary=[], items=[item]), Grounder(1,text,spans), date(2026,12,1))
    assert (verified["owner"], verified["owner_status"], verified["confirmation_source"], verified["evidence_status"]) == (
        person, "explicit", "ai_confirmed", "verified")
    assert verified["due_time_display"] == ("2026-12-04 12:00" if deadline else None)
    assert [r["segment_index"] for r in verified["source_refs"]] == [0, 1]


@pytest.mark.parametrize("veto", ["这项任务暂不定。", "不过今天先不定。", "联系周敏的任务取消。", "不要联系周敏。", "这项任务已被否决。"])
@pytest.mark.parametrize("quote_all", [False, True])
def test_later_veto_on_same_task_wins(veto, quote_all):
    reply = "可以，你负责联系。"
    text, _, spans = prepare("李航：我可以联系周敏。\n陈晨：" + reply + veto, 1000)
    evidence = [Quote(quote=reply + veto if quote_all else reply, segment_index=1)]
    item = action("李航负责联系周敏", None, evidence)
    item.owner_status = "unmentioned"
    _, _, (verified,) = verify(Extraction(summary=[], items=[item]), Grounder(1,text,spans), None)
    assert (verified["owner"], verified["owner_status"], verified["confirmation_source"]) == (None, "tbd", "unconfirmed")


@pytest.mark.parametrize("content,name,state", [("由王悦整理材料", "王悦", "explicit"), ("整理材料，由王悦负责。", "王悦", "explicit"),
                                            ("李航负责整理材料", None, "tbd"), ("王悦负责联系嘉宾", None, "tbd")])
def test_named_content_requires_supporting_assignment(content, name, state):
    text, _, spans = prepare("王悦：我负责整理材料。预算暂不定。不要对外发布消息。", 1000)
    evidence = [Quote(quote=spans[0].text, segment_index=0)]
    item = action(content, None, evidence)
    item.owner_status = "unmentioned"
    _, _, (verified,) = verify(Extraction(summary=[], items=[item]), Grounder(1,text,spans), None)
    assert (verified["owner"], verified["owner_status"]) == (name, state)
    assert verified["evidence_status"] == ("verified" if name else "needs_review")


def test_summary_deduplicates_across_sections_and_links_subclauses(client, monkeypatch):
    time = "本周五下午三点原地再碰一次"
    source = f"陈晨：{time}。赵宁负责确认场地。场地有变动风险。"
    mid = create(client, source)["id"]
    quote = Quote(quote=source, segment_index=0)
    def claim(text):
        return Claim(content=text, evidence=[quote])
    decision = action(time, None, [quote]).model_copy(update={"item_type":"conclusion", "owner_status":"unmentioned"})
    result = Extraction(summary=[claim("本次会议主要讨论："+time+"。讨论筹备安排。"),
                                 claim("核心结论："+time+"。"), claim("行动待办：确认场地。"),
                                 claim("其他重要信息：周五下午三点原地再碰一次。场地有变动风险。")],
                        items=[decision, action("确认场地", "赵宁", [quote])])
    monkeypatch.setattr(llm_client, "extract", lambda *_:result)
    minutes = data(gen(client,mid))
    assert minutes["summary"].count("周五下午三点原地再碰一次") == 1
    assert "本次会议主要讨论：讨论筹备安排。" in minutes["summary"]
    assert "其他重要信息：场地有变动风险。" in minutes["summary"]
    assert "：赵宁确认场地。" in minutes["summary"]
    ref, = minutes["summary_source_refs"]
    assert ref["anchor_texts"] == ["讨论筹备安排", time, "赵宁确认场地", "场地有变动风险"]
    assert all(a in minutes["summary"] for a in ref["anchor_texts"])
    item, = minutes["action_items"]
    changed = data(client.patch(f"/api/v1/minutes/{minutes['id']}", json={"revision_no":minutes["revision_no"],
                        "items":[{"id":item["id"], "content":"落实场地"}]}))
    updated, = changed["summary_source_refs"]
    assert updated["anchor_texts"] == ["讨论筹备安排", time, "赵宁落实场地", "场地有变动风险"]
    assert all(a in changed["summary"] for a in updated["anchor_texts"])
    assert data(client.get(f"{BASE}/{mid}/minutes")) == changed


def test_manual_summary_merges_locations_and_ignores_stale_anchors(client):
    mid = create(client, "赵宁负责确认场地。")["id"]
    minutes = data(gen(client, mid))
    url = f"/api/v1/minutes/{minutes['id']}"
    ref = minutes["action_items"][0]["source_refs"][0]
    summary = "已明确任务。赵宁确认场地。"
    updated = data(client.patch(url, json={"revision_no":1, "summary":summary, "summary_source_refs":[
        {**ref, "anchor_texts":["已明确任务", "　", 12, "过期", "已明确任务"]},
        {**ref, "match_level":"manual", "anchor_texts":["赵宁确认场地", "已明确任务"]}]}))
    merged, = updated["summary_source_refs"]
    assert merged["anchor_texts"] == ["已明确任务", "赵宁确认场地"]
    edited = data(client.patch(url, json={"revision_no":2, "summary":"赵宁确认场地。"}))
    assert edited["summary_source_refs"][0]["anchor_texts"] == ["赵宁确认场地"]
    legacy = {k:v for k,v in ref.items() if k != "anchor_texts"}
    updated = data(client.patch(url, json={"revision_no":3, "summary_source_refs":[legacy, legacy]}))
    assert len(updated["summary_source_refs"]) == 1 and updated["summary_source_refs"][0]["anchor_texts"] is None


def test_read_saved_refs_deduplicates_legacy_source_locations(client):
    from app.models import Minutes

    mid = create(client, "赵宁负责确认场地。")["id"]
    minutes = data(gen(client, mid))
    ref = minutes["action_items"][0]["source_refs"][0]
    with client.app.state.db.write() as session:
        saved = session.get(Minutes, minutes["id"])
        saved.summary_source_refs = [ref, {**ref, "anchor_texts":["赵宁", "赵宁", "过期锚点"]}]
    merged, = data(client.get(f"{BASE}/{mid}/minutes"))["summary_source_refs"]
    assert merged["anchor_texts"] == ["赵宁"]


def test_warning_after_comma_has_its_own_task_scope():
    reply = "那你先出个初稿，周五中午十二点前发群里，海报不要对外发布。"
    text, _, spans = prepare("王悦：我可以先做海报。\n陈晨：" + reply, 1000)
    item = action("做海报初稿", "王悦", [Quote(quote=reply, segment_index=1)])
    item.due_date_raw, item.due_date_status = "周五中午十二点前", "explicit"
    _, _, (verified,) = verify(Extraction(summary=[], items=[item]), Grounder(1,text,spans), date(2026,12,1))
    assert (verified["owner"], verified["due_time_display"], verified["confirmation_source"]) == (
        "王悦", "2026-12-04 12:00", "ai_confirmed")


def test_summary_merges_disjoint_unicode_ranges_only_with_bound_document(client):
    from app.models import Minutes
    from app.services.verifier import merge_summary_refs

    raw = "陈晨：先讨论预算。中间隔着𠮷😀。确定方案。\n王悦：明白。"
    mid = create(client, raw)["id"]
    minutes = data(gen(client, mid))
    text, _, spans = prepare(raw, 1000)
    grounder = Grounder(minutes["document_id"], text, spans)
    first, last, other = [grounder.match(Quote(quote=q, segment_index=i)) for i, q in
                          [(0, "先讨论预算。"), (0, "确定方案。"), (1, "明白。")]]
    summary = "讨论预算，方案确定，王悦知悉。"
    refs = [{**first, "anchor_texts":["讨论预算"]}, {**last, "anchor_texts":["方案确定", "讨论预算"]},
            {**other, "anchor_texts":["王悦知悉"]}]
    # 没有原文无法合并区间中间的字符，只能去除完全相同的坐标。
    assert len(merge_summary_refs([*refs, refs[0]], summary)) == 3
    expected, separate = merge_summary_refs(refs, summary, grounder)
    assert (expected["char_start"], expected["char_end"]) == (first["char_start"], last["char_end"])
    assert expected["quote"] == text[expected["char_start"]:expected["char_end"]] == "先讨论预算。中间隔着𠮷😀。确定方案。"
    assert expected["anchor_texts"] == ["讨论预算", "方案确定"] and separate == refs[-1]
    # 已保存的旧稿在读取和重新编辑时同样只返回一个同段按钮。
    with client.app.state.db.write() as session:
        row = session.get(Minutes, minutes["id"])
        row.summary, row.summary_source_refs = summary, refs
    assert data(client.get(f"{BASE}/{mid}/minutes"))["summary_source_refs"] == [expected, separate]
    saved = data(client.patch(f"/api/v1/minutes/{minutes['id']}", json={
        "revision_no":minutes["revision_no"], "summary":summary, "summary_source_refs":refs}))
    assert saved["summary_source_refs"] == [expected, separate]


@pytest.mark.parametrize("raw_due", ["这周五下午三点", "本周五下午三点", "周五下午三点"])
def test_meeting_time_leads_its_agenda(raw_due):
    text, _, spans = prepare("陈晨：这周五下午三点，还是这里。到时主要看场地、嘉宾反馈、海报初稿和报名表，决定能不能正式发布。", 1000)
    task = Candidate(item_type="action_item", content="周五下午三点在原地点再碰头，主要看场地、嘉宾反馈、海报初稿和报名表，决定能否正式发布。",
                     evidence=[Quote(quote=text, segment_index=0)], owner=None, owner_status="unmentioned",
                     due_date_raw=raw_due, due_date_status="explicit", confidence=96)
    _, _, (item,) = verify(Extraction(summary=[], items=[task]), Grounder(1, text, spans), date(2026, 12, 1))
    assert (item["due_date"], item["due_time_display"], item["due_date_status"]) == (
        date(2026, 12, 4), "2026-12-04 15:00", "explicit")
    assert item["confirmation_source"] == "ai_confirmed"


@pytest.mark.parametrize("quote,task,when,valid", [
    ("明天下午五点前，整理预算；周五中午十二点前，核对报名表。", "整理预算", "明天下午五点前", True),
    ("明天下午五点前，整理预算；周五中午十二点前，核对报名表。", "核对报名表", "周五中午十二点前", True),
    ("明天下午五点前，整理预算；周五中午十二点前，核对报名表。", "核对报名表", "明天下午五点前", False),
    ("整理预算，明天下午五点前，核对报名表。", "核对报名表", "明天下午五点前", False),
    ("下周五下午三点，核对报名表。", "核对报名表", "周五下午三点", False),
    ("明天，整理预算，周五，核对报名表。", "核对报名表", "周五", True),
    ("明天，整理预算，周五，核对报名表。", "整理预算", "周五", False),
    ("先整理预算，接下来，周五，核对报名表。", "核对报名表", "周五", True),
])
def test_fronted_deadlines_stay_with_their_own_task(quote, task, when, valid):
    text, _, spans = prepare("陈晨：" + quote, 1000)
    candidate = Candidate(item_type="action_item", content=task, evidence=[Quote(quote=text, segment_index=0)],
                          owner=None, owner_status="unmentioned", due_date_raw=when, due_date_status="explicit")
    _, _, (item,) = verify(Extraction(summary=[], items=[candidate]), Grounder(1, text, spans), date(2026, 12, 1))
    assert item["due_date_status"] == ("explicit" if valid else "tbd")
    assert bool(item["due_date"]) == valid


@pytest.mark.parametrize("kind", ["conclusion", "action_item", "question"])
def test_item_ranges_merge_after_verification_and_for_saved_edits(client, kind):
    from app.models import MinutesItem

    raw = "陈晨：讨论预算。中间的𠮷😀也要保留。确定方案。"
    mid = create(client, raw)["id"]
    minutes = data(gen(client, mid))
    text, _, spans = prepare(raw, 1000)
    grounder = Grounder(minutes["document_id"], text, spans)
    evidence = [Quote(quote=s, segment_index=0) for s in ("讨论预算。", "确定方案。")]
    candidate = Candidate(item_type=kind, content="讨论预算", evidence=evidence, owner=None,
                          owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned")
    _, _, (item,) = verify(Extraction(summary=[], items=[candidate]), grounder, date(2026, 12, 1))
    merged, = item["source_refs"]
    assert text[merged["char_start"]:merged["char_end"]] == merged["quote"] == raw.split("：")[1]
    refs = [grounder.match(q) for q in evidence]
    url = f"/api/v1/minutes/{minutes['id']}"
    saved = data(client.patch(url, json={"revision_no":1, "items":[{"item_type":kind, "content":"人工核对",
                                                                   "source_refs":refs}]}))
    group = {"question":"pending_items", "conclusion":"conclusions", "action_item":"action_items"}[kind]
    added = next(i for i in saved[group] if i["content"] == "人工核对")
    assert added["source_refs"] == [merged]
    # 校验真实落库，并模拟旧稿只读回显时遇到尚未合并的两个区间。
    with client.app.state.db.write() as session:
        row = session.get(MinutesItem, added["id"])
        assert row.source_refs == [merged]
        row.source_refs = refs[::-1]
    # 即使当前原文已替换，也必须从该份纪要绑定的旧版本重切。
    data(client.post(f"{BASE}/{mid}/documents", json={"raw_text":"新稿正文和原来的坐标不同。", "confirm_overwrite":True}))
    read = data(client.get(f"{BASE}/{mid}/minutes"))
    assert next(i for i in read[group] if i["id"] == added["id"])["source_refs"] == [merged]


def test_merged_display_range_cannot_supply_uncited_action_evidence():
    text, _, spans = prepare("陈晨：先讨论议程。周五提交预算。接下来看其他事。", 1000)
    candidate = Candidate(item_type="action_item", content="提交预算", owner=None, owner_status="unmentioned",
                          due_date_raw="周五", due_date_status="explicit", confidence=98,
                          evidence=[Quote(quote=q, segment_index=0) for q in ["先讨论议程。", "接下来看其他事。"]])
    _, _, (item,) = verify(Extraction(summary=[], items=[candidate]), Grounder(4, text, spans), date(2026, 12, 1))
    ref, = item["source_refs"]
    assert "周五提交预算" in ref["quote"] == text[ref["char_start"]:ref["char_end"]]
    assert (item["confirmation_source"], item["evidence_status"], item["due_date_status"]) == (
        "unconfirmed", "needs_review", "tbd")
