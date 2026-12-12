"""原文定位、对话归属、数量与否定核对，以及多个摘要锚点的回归。"""
from datetime import date
import pytest
from app.schemas.llm import Candidate, Claim, Extraction, Quote
from app.services.transcript import prepare
from app.services.datetime_parser import checked_deadline, DATE_EXPR, deadline_values
from app.services.grounder import Grounder, merge_summary_refs
from app.services.verifier import verify
from app.services import llm_client
from conftest import BASE, create, data, gen

DAY = date(2026, 12, 1)


def candidate(kind, content, evidence, owner=None, due=None):
    return Candidate(item_type=kind, content=content, evidence=evidence, owner=owner,
                     owner_status="explicit" if owner else "unmentioned", confidence=96,
                     due_date_raw=due, due_date_status="explicit" if due else "unmentioned")


@pytest.mark.parametrize("claim,source,expected", [
    ("确认她是否愿意", "确认她愿不愿意", True), ("确认时间是否方便", "确认时间方不方便", True),
    ("确认她是否有意向", "确认她有没有意向", True), ("她愿意参加", "她不愿意参加", False),
    ("联系三位确认时间是否方便", "联系两位确认时间方不方便", False),
    ("联系张老师确认她是否方便", "不要联系张老师确认她是否方便", False),
])
def test_spoken_question_keeps_quantities_and_negation(claim, source, expected):
    from app.services.verifier import supported

    assert supported(claim, [source]) is expected


@pytest.mark.parametrize("reply", ["可以，但今天先不定。", "暂不定。", "可以。不过报名表不用做了。", "可以，你负责做海报。",
                                  "可以，王悦负责制作报名表。", "可以，但由王悦制作报名表。"])
def test_forward_approval_cannot_override_veto_or_change_of_task(reply):
    text, _, spans = prepare(f"赵宁：我可以一起做报名表。\n陈晨：{reply}", 1000)
    offer = candidate("action_item", "赵宁负责制作报名表", [Quote(quote=spans[0].text, segment_index=0)], "赵宁")
    _, _, (saved,) = verify(Extraction(summary=[], items=[offer]), Grounder(1, text, spans), DAY)
    assert (saved["owner"], saved["confirmation_source"]) == (None, "unconfirmed")


def test_dialogue_labels_keep_speaker_and_exact_offsets():
    rows = ["第一场会议：库存核验。", "赵宁：可以。", "还有一个情况：前几天做了投票。",
            "另外补充一点：请留意时间。", "注意：只算一次。比如：同一份表。", "最后一个问题：期限。",
            "欧阳晓晴：知道了。", "Bob Smith: OK.", "Speaker 1: Done.", "会议时间：下午三点。", "Alice: Bye."]
    text, _, spans = prepare("\n".join(rows), 2000)
    assert [s.speaker for s in spans] == [None, "赵宁", "欧阳晓晴", "Bob Smith", "Speaker 1", None, "Alice"]
    assert spans[1].text == "\n".join(rows[1:6])
    assert all(text[s.char_start:s.char_end] == s.text for s in spans)
    _, _, plain = prepare("注意：需要核实。请交叉检查。\n结论：复查完成。", 500)
    assert [s.speaker for s in plain] == [None, None, None]


@pytest.mark.parametrize("previous,reply,ok", [
    ("吴芳：库存已经盘点。\n会议时间：盲审前。", "请你先核对清单。", True),
    ("吴芳：库存已经盘点。", "那挺关键的，你把清单提前核对好。", True),
    ("吴芳：库存已经盘点。", "你明天核对清单。", True),
    ("吴芳：库存已经盘点。", "你核对一下清单。", True),
    ("吴芳：库存已经盘点。\n林敏：我也看过。", "你先核对清单。", False),
    ("林敏：库存已经盘点。", "你先核对清单。", False),
    ("吴芳：库存已经盘点。", "你觉得清单还需要核对吗？", False),
    ("张平：清单在这。\n吴芳：库存已经盘点。", "张平，你先核对清单。", False),
    ("吴芳：库存已经盘点。", "你先核对清单。不过现在改由张平负责核对清单。", False),
    ("吴芳：库存已经盘点。", "你先核对清单。不过改让陈平核对清单。", False),
    ("吴芳：库存已经盘点。", "你先核对清单。不过今天先不定。", False),
    ("吴芳：库存已经盘点。", "你先核对清单。负责人人选待定。", False),
    ("吴芳：库存已经盘点。", "你先核对清单。赵强负责整理预算。", True),
])
def test_direct_address_uses_closest_speaker_and_explicit_assignment(previous, reply, ok):
    task = candidate("action_item", "核对清单", [Quote(quote=reply)], "吴芳")
    _, _, (item,) = check(previous + "\n主持：" + reply, task, DAY)
    assert (item["owner"] == "吴芳") is ok
    assert (item["confirmation_source"] == "ai_confirmed") is ok


def test_existing_document_reads_corrected_speakers_without_renumbering(client, monkeypatch):
    from sqlalchemy import select
    from app.models import MeetingSegment

    first, label, directive = "赵宁：可以。", "还有一个情况：入口开放了。", "陈晨：你先检查入口。"
    raw = "\n".join((first, label, directive))
    mid = create(client, raw)["id"]
    url = f"{BASE}/{mid}"
    doc = data(client.get(url + "/document"))
    # 还原历史解析器的三个已持久化区间，保留指派句的老段号 2。
    with client.app.state.db.write() as session:
        first_row, last_row = session.scalars(select(MeetingSegment).where(
            MeetingSegment.document_id == doc["id"]).order_by(MeetingSegment.segment_index)).all()
        first_row.text, first_row.char_end = first, len(first)
        last_row.segment_index = 2
        session.flush()
        middle = MeetingSegment(document_id=doc["id"], segment_index=1, speaker="还有一个情况",
                                char_start=len(first)+1, char_end=last_row.char_start-1, text=label, uncertain=False)
        session.add(middle)
    segments = data(client.get(url + "/document"))["segments"]
    assert [(s["segment_index"], s["speaker"]) for s in segments] == [(0, "赵宁"), (1, "赵宁"), (2, "陈晨")]
    assert all(raw[s["char_start"]:s["char_end"]] == s["text"] for s in segments)

    def model(_db, _config, _rid, spans, *_):
        assert [s.speaker for s in spans] == ["赵宁", "赵宁", "陈晨"]
        return Extraction(summary={}, items=[Candidate(item_type="action_item", content="检查入口", owner="赵宁",
                          owner_status="explicit", due_date_raw=None, due_date_status="unmentioned",
                          evidence=[Quote(quote=directive, segment_index=2)])])
    monkeypatch.setattr(llm_client, "extract", model)
    item, = data(gen(client, mid))["action_items"]
    assert item["owner"] == "赵宁" and [r["segment_index"] for r in item["source_refs"]] == [1, 2]


def check(source, item, day, summary=None):
    text, _, segments = prepare(source, 4000)
    result = Extraction(items=[item], summary=[] if summary is None else summary)
    return verify(result, Grounder(1, text, segments), day)


def test_pending_questions_need_both_similar_topics_and_common_sources():
    budget = "人均补贴 100 元和 150 元两个方案都待确认。"
    text, _, spans = prepare(f"张丽：替补嘉宾未定。替补嘉宾下周再确认。摄影人选未定。{budget}\n李明：替补嘉宾继续跟进。", 1000)

    def question(content, quote):
        return Candidate(item_type="question", content=content, evidence=[Quote(quote=quote)],
                         owner=None, owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned")

    candidates = [
        question("替补嘉宾待确认", "替补嘉宾未定。"),
        question("替补嘉宾尚未确定", "替补嘉宾下周再确认。"),
        question("摄影人选待确认", "摄影人选未定。"),
        question("替补嘉宾待确认", "替补嘉宾继续跟进。"),
        question("是否采用人均补贴 100 元方案", budget),
        question("是否采用人均补贴 150 元方案", budget),
    ]
    summary, _, items = verify(Extraction(summary={}, items=candidates), Grounder(1, text, spans), None)
    assert [i["content"] for i in items] == [candidates[i].content for i in (0, 2, 3, 4, 5)]
    assert "另有 5 项待确认" in summary
    ref, = items[0]["source_refs"]
    assert ref["quote"] == text[ref["char_start"]:ref["char_end"]] == "替补嘉宾未定。替补嘉宾下周再确认。"


@pytest.mark.parametrize("raw,day,expected", [
    ("周二中午十二点前", date(2026, 12, 11), "2026-12-15 12:00"),
    ("本周二中午十二点前", date(2026, 12, 11), "2026-12-08 12:00"),
    ("这周二", date(2026, 12, 11), "2026-12-08"), ("周五", date(2026, 12, 11), "2026-12-11"),
    ("周五下午三点", date(2026, 12, 1), "2026-12-04 15:00"),
    ("星期一", date(2027, 1, 1), "2027-01-04"), ("下下周二", date(2026, 12, 11), "2026-12-22")])
def test_relative_weekday_rollover(raw, day, expected):
    assert deadline_values(raw, day)[1] == expected


@pytest.mark.parametrize("raw,meeting_date,expected", [
    ("一月二号上午九点", DAY, "2026-01-02 09:00"),
    ("2028年二月二十九日", DAY, "2028-02-29"),
    ("十二月三十一日", None, None),
    ("二月二十九日", DAY, None),
    ("十月一二日", DAY, None),
    ("三四月五日", DAY, None),
])
def test_spoken_month_day_keeps_year_and_precision(raw, meeting_date, expected):
    grounded, fields = checked_deadline(raw, "explicit", [f"请在{raw}提交。"], meeting_date)
    assert grounded and fields["due_date_raw"] == raw
    assert fields["due_time_display"] == (expected or raw)
    assert fields["due_date_status"] == ("explicit" if expected else "tbd")


@pytest.mark.parametrize("raw,day,expected", [
    ("两周后", date(2026, 11, 2), date(2026, 11, 16)), ("3天后", date(2026, 12, 30), date(2027, 1, 2)),
    ("三天内", date(2028, 2, 27), date(2028, 3, 1)), ("一周内", DAY, date(2026, 12, 8)),
    ("两个星期后", DAY, date(2026, 12, 15)), ("in 2 weeks", DAY, date(2026, 12, 15)),
    ("in 3 days", DAY, date(2026, 12, 4)), ("两周后", None, None), ("3个工作日内", DAY, None), ("尽快", DAY, None),
])
def test_calendar_duration_deadlines(raw, day, expected):
    assert DATE_EXPR.fullmatch(raw)
    grounded, fields = checked_deadline(raw, "explicit", [f"交付期限为 {raw}。"], day)
    assert grounded and fields["due_date"] == expected and fields["due_date_raw"] == raw
    assert fields["due_date_status"] == ("explicit" if expected else "tbd")
    assert fields["due_time_display"] == (expected.isoformat() if expected else raw)


def test_duration_evidence_accepts_equivalent_numerals_but_keeps_approximation_unresolved():
    grounded, fields = checked_deadline("2周后", "explicit", ["两周后交接。"], DAY)
    assert grounded and fields["due_date"] == date(2026, 12, 15)
    assert deadline_values("三五天内", DAY) == (None, "三五天内")


def test_synonymous_negation_preserves_supported_assignment():
    from app.services.transcript import loses_negation

    quote = "我负责核对索引，前次校验不需要再做一遍。"
    item = candidate("action_item", "核对索引，前次校验不再重做", [Quote(quote=quote)], "顾朗")
    _, _, (saved,) = check("顾朗：" + quote, item, DAY)
    assert saved["confirmation_source"] == "ai_confirmed" and saved["owner"] == "顾朗"
    assert loses_negation("不再重做", "再重做，旁件不动")
    assert loses_negation("不再重做", "索引已更新")


def test_core_summary_uses_only_confirmed_cards_even_with_shared_evidence():
    text, _, spans = prepare("任枫：编号沿用原表，签收安排另行复核。", 1000)
    ref = Quote(quote=spans[0].text, segment_index=0)
    kept = candidate("conclusion", "编号沿用原表", [ref])
    unsure = candidate("conclusion", "签收安排另行复核", [ref])
    unsure.low_confidence = True
    claims = [Claim(content=c.content, evidence=[ref]) for c in (unsure, kept)]
    out, _, cards = verify(Extraction(summary={"conclusions": claims}, items=[kept, unsure]),
                           Grounder(1, text, spans), DAY)
    assert [c["confirmation_source"] for c in cards] == ["ai_confirmed", "unconfirmed"]
    assert "核心结论（共 1 项）：编号沿用原表。" in out.splitlines()


@pytest.mark.parametrize("source,quote,name,expected", [
    ("主持：许敏校准温控器。", "许敏校准温控器", "许敏", "许敏"),
    ("主持：请联系许敏校准温控器。", "许敏校准温控器", "许敏", None),
    ("主持：不是许敏负责校准温控器。", "许敏负责校准温控器", "许敏", None),
    ("许敏：我来校准温控器。\n主持：可以，但负责人暂时待定。", "我来校准温控器", "许敏", None),
    ("许敏：我可以校准温控器。记录已归档。\n主持：可以。", "记录已归档", "许敏", None),
    ("许敏：我可以校准温控器。\n主持：可以，改由赵刚负责校准温控器。\n主管：好。",
     "我可以校准温控器", "许敏", None),
])
def test_owner_role_is_checked_against_original_clause(source, quote, name, expected):
    item = Candidate(item_type="action_item", content="校准温控器", owner=name, owner_status="explicit",
                     due_date_raw=None, due_date_status="unmentioned", evidence=[Quote(quote=quote)])
    _, _, (saved,) = check(source, item, None)
    assert saved["owner"] == expected
    assert (saved["confirmation_source"] == "ai_confirmed") is bool(expected)


def test_unverified_number_cannot_enter_summary_via_question_fallback():
    source = "参会人数暂不定。"
    item = Candidate(item_type="question", content="是否邀请9999人参会", evidence=[Quote(quote=source)],
                     owner=None, owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned")
    summary, refs, _ = check(source, item, None, {"other": []})
    assert "9999" not in summary
    assert all("9999" not in a for r in refs for a in r["anchor_texts"])


def test_structured_fallback_keeps_two_independent_decisions_from_same_quote():
    statement = "资料仅供内部使用。复审周期改为双周。"
    text, _, segments = prepare("主管：" + statement, 1000)
    items = [Candidate(item_type="conclusion", content=row, owner=None, owner_status="unmentioned",
                       due_date_raw=None, due_date_status="unmentioned", evidence=[Quote(quote=statement)])
             for row in ("资料仅供内部使用", "复审周期改为双周")]
    summary, refs, _ = verify(Extraction(summary={}, items=items), Grounder(1, text, segments), None)
    assert "核心结论（共 2 项）：资料仅供内部使用；复审周期改为双周。" in summary.splitlines()
    assert len(refs) == 1


@pytest.mark.parametrize("body,content,owner,expected", [
    ("李航，你负责准备转接头，并和赵宁一起测投影、声音和网络。下周二下午六点前完成。",
     "李航负责准备转接头，并和赵宁一起测试投影、声音和网络，下周二下午六点前完成。", "李航、赵宁", "李航、赵宁"),
    ("由王悦、赵宁共同跟进物料交付。", "由王悦、赵宁共同跟进物料交付。", "王悦、赵宁", "王悦、赵宁"),
    ("何敏与林涛一起核对账目。", "核对账目", "何敏/林涛", "何敏、林涛"),
    ("周凯、邱敏及孙杰共同整理样本清单。", "整理样本清单", "周凯、邱敏及孙杰", "周凯、邱敏、孙杰"),
    ("Alice and Bob will test audio equipment.", "test audio equipment", "Alice and Bob", "Alice、Bob"),
    ("Alice will test audio equipment with Bob.", "Alice will test audio equipment with Bob.", "Alice and Bob", "Alice、Bob"),
])
def test_joint_assignees_have_individual_evidence(body, content, owner, expected):
    text, _, segments = prepare("主持：" + body, 1000)
    task = candidate("action_item", content, [Quote(quote=body, segment_index=0)], owner)
    if "下周二" in content:
        task.due_date_raw, task.due_date_status = "下周二下午六点前", "explicit"
    summary, refs, (item,) = verify(Extraction(summary=[], items=[task]), Grounder(1, text, segments), date(2026, 12, 1))
    assert (item["owner"], item["owner_status"], item["confirmation_source"]) == (expected, "explicit", "ai_confirmed")
    if task.due_date_raw:
        assert item["due_time_display"] == "2026-12-08 18:00"
    assert all(text[r["char_start"]:r["char_end"]] == r["quote"] for r in refs)


@pytest.mark.parametrize("opening", ["今天过一下设备验收进展。", "先同步一下库存盘点情况。", "核对一下本季度排班安排。"])
def test_review_opening_is_used_when_model_omits_discussion(opening):
    text, _, spans = prepare(f"主持：各位好。{opening}\n陈晨：轮岗改为双周一次。", 1000)
    task = candidate("conclusion", "轮岗改为双周一次", [Quote(quote="轮岗改为双周一次")])
    summary, refs, _ = verify(Extraction(summary=[], items=[task]), Grounder(1, text, spans), None)
    assert summary.splitlines()[0] == "本次会议主要讨论：" + opening
    assert any(r["segment_index"] == 0 and opening.rstrip("。") in r["anchor_texts"] for r in refs)


def test_without_opening_discussion_uses_verified_topics():
    text, _, spans = prepare("主持：值班频率改为每月一次。\n方兰：我负责整理客户反馈。", 1000)
    items = [candidate("conclusion", "值班频率改为每月一次", [Quote(quote="值班频率改为每月一次。")]),
             candidate("action_item", "整理客户反馈", [Quote(quote="我负责整理客户反馈。")], "方兰")]
    # 旧格式可能把行动项与结论写在同一句。两栏均需回到各自的原文依据。
    mixed = Claim(content="核心结论：值班频率改为每月一次，整理客户反馈。",
                  evidence=[ref for task in items for ref in task.evidence])
    summary, refs, _ = verify(Extraction(summary=[mixed], items=items), Grounder(1, text, spans), None)
    assert "客户反馈" not in next(s for s in summary.splitlines() if s.startswith("核心结论"))
    overview = summary.splitlines()[0]
    assert "值班频率" in overview and "客户反馈" in overview and "每月一次" in overview
    assert {r["segment_index"] for r in refs if any(a in overview for a in r["anchor_texts"])} == {0, 1}


def test_partial_summary_evidence_cannot_smuggle_an_unrelated_topic():
    text, _, spans = prepare("主持：本周核对物资交接记录。", 1000)
    claim = Claim(content="本次会议主要讨论：核对物资交接记录，竞标海外油田。",
                  evidence=[Quote(quote="本周核对物资交接记录。"), Quote(quote="完全不存在的另一段话。")])
    summary, refs, _ = verify(Extraction(summary=[claim], items=[]), Grounder(1,text,spans), None)
    assert "物资交接记录" in summary and "海外油田" not in summary
    assert len(refs) == 1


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


@pytest.mark.parametrize("veto", ["这项任务暂不定。", "不过今天先不定。", "联系周敏的任务取消。", "不要联系周敏。", "这项任务已被否决。"])
@pytest.mark.parametrize("quote_all", [False, True])
def test_later_veto_on_same_task_wins(veto, quote_all):
    reply = "可以，你负责联系。"
    text, _, spans = prepare("李航：我可以联系周敏。\n陈晨：" + reply + veto, 1000)
    evidence = [Quote(quote=reply + veto if quote_all else reply, segment_index=1)]
    item = candidate("action_item", "李航负责联系周敏", evidence, "李航")
    _, _, (verified,) = verify(Extraction(summary=[], items=[item]), Grounder(1,text,spans), None)
    assert (verified["owner"], verified["owner_status"], verified["confirmation_source"]) == (None, "tbd", "unconfirmed")


def test_summary_merges_disjoint_unicode_ranges_only_with_bound_document(client):
    from app.models import Minutes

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
    assert saved["revision_no"] == minutes["revision_no"]
    # 修改事项时不能把用于展示的合并区间写回旧摘要。
    data(client.patch(f"/api/v1/minutes/{minutes['id']}", json={
        "revision_no": saved["revision_no"], "items": [{"item_type": "question", "content": "何时复核？"}]}))
    with client.app.state.db.read() as session:
        assert session.get(Minutes, minutes["id"]).summary_source_refs == refs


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
    assert data(client.patch(url, json={"revision_no": read["revision_no"],
                                        "items": [{"id": added["id"], "source_refs": [merged]}]})) == read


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
