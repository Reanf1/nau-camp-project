"""v3.5 的内部模型契约与跨业务盲测。"""
from datetime import date

import pytest

from app.schemas.llm import Candidate, Claim, Extraction, Quote, SummarySections
from app.services.transcript import pending_question, prepare
from app.services.verifier import Grounder, deadline_values, verify


def check(source, item, day, summary=None):
    text, _, segments = prepare(source, 4000)
    result = Extraction(items=[item], summary=[] if summary is None else summary)
    return verify(result, Grounder(1, text, segments), day)


@pytest.mark.parametrize("phrase", ["不作决定", "不做决定", "未作决定", "没作决定", "没做决定", "没有作决定"])
def test_pending_question_preserves_negative_decision(phrase):
    assert pending_question(f"陈晨：对预算调整{phrase}。") == f"对预算调整{phrase}。"


@pytest.mark.parametrize("decision", ["决定", "确定", "拍板", "敲定"])
def test_pending_question_removes_affirmative_decision(decision):
    assert pending_question(f"会议一致{decision}调整预算。") == "调整预算。"


def test_pending_question_omits_redundant_parenthetical_status():
    assert pending_question("今天不决定抽奖事项，先把活动本身准备好") == "今天不决定抽奖事项，先把活动本身准备好"
    assert pending_question("目前不决定录像，宣传中不承诺提供回放（未确定）") == "目前不决定录像，宣传中不承诺提供回放"
    assert pending_question("是否采用外包方案（待确认）") == "是否采用外包方案"
    assert pending_question("待下周一拿到两家报价单后再决定。") == "待下周一拿到两家报价单后再决定。"
    assert pending_question("待听取各社团团长意见后确定。") == "待听取各社团团长意见后确定。"
    assert pending_question("均留待征求团长意见后于下周定稿会确定。") == "均留待征求团长意见后于下周定稿会确定。"


def test_compound_object_nouns_not_mistaken_for_joint_owners():
    source = "张凯负责决赛现场网络压测和直播推流测试。"
    task = Candidate(item_type="action_item", content="网络压测和直播推流测试", owner="张凯",
                     owner_status="explicit", due_date_raw=None, due_date_status="unmentioned",
                     evidence=[Quote(quote=source)])
    _, _, (saved,) = check(source, task, None)
    assert (saved["owner"], saved["confirmation_source"]) == ("张凯", "ai_confirmed")


def test_spaced_chinese_month_day_matches_unspaced_claim():
    from app.services.datetime_parser import numbers_supported
    assert numbers_supported("决赛定于12月14日举行", "决赛时间定在 12 月 14 日全天")
    assert not numbers_supported("决赛定于12月15日举行", "决赛时间定在 12 月 14 日全天")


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


@pytest.mark.parametrize("cited", [[0], [1], [0, 1]])
def test_new_deliverable_offer_without_domain_dictionary(cited):
    turns = ["孙敏：发版公告我这边可以先写一版。", "钱源：你先出初稿，周五上午十一点前发群里审。"]
    item = Candidate(item_type="action_item", content="孙敏负责撰写发版公告初稿并发群里审阅", owner="孙敏",
                     owner_status="explicit", due_date_raw="周五上午十一点前", due_date_status="explicit",
                     evidence=[Quote(quote=turns[i], segment_index=i) for i in cited])
    _, _, (saved,) = check("\n".join(turns), item, date(2026, 12, 8))
    assert (saved["owner"], saved["due_time_display"], saved["confirmation_source"]) == (
        "孙敏", "2026-12-11 11:00", "ai_confirmed")
    assert [r["segment_index"] for r in saved["source_refs"]] == [0, 1]


@pytest.mark.parametrize("claim,ok", [
    ("义卖场地由南门广场改为食堂北侧连廊，摊位上限从六个缩减为四个", True),
    ("义卖场地改为食堂北侧连廊，上限从六个缩减为五个", False)])
def test_replacement_is_a_positive_decision(claim, ok):
    raw = "南门广场批不下来了，改到食堂北侧连廊，摊位上限从六个缩到四个。"
    item = Candidate(item_type="conclusion", content=claim, evidence=[Quote(quote=raw)], owner=None,
                     owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned")
    _, _, (saved,) = check(raw, item, None)
    assert (saved["confirmation_source"] == "ai_confirmed") is ok


@pytest.mark.parametrize("raw,claim,ok", [
    ("不购买直播服务。", "决定购买直播服务", False), ("不承诺回放。", "承诺回放", False),
    ("取消备用方案。", "通过备用方案", False), ("不开放报名，开放资料下载。", "开放资料下载", True),
    ("上午暂不定，最终决定采用月度轮值。", "采用月度轮值", True)])
def test_explicit_veto_is_scoped_to_the_decision(raw, claim, ok):
    item = Candidate(item_type="conclusion", content=claim, evidence=[Quote(quote=raw)], owner=None,
                     owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned")
    _, _, (saved,) = check(raw, item, None)
    assert (saved["confirmation_source"] == "ai_confirmed") is ok


def test_structured_sections_preserve_model_wording_and_located_partial_refs():
    raw = "先同步一下最新情况。\n今天过一下进展。\n验收地点改为北区。\n清单周五提交。"
    ref = Quote(quote="验收地点改为北区。")
    item = Candidate(item_type="conclusion", content="验收地点改为北区", evidence=[ref], owner=None,
                     owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned")
    claim = Claim(content="验收地点已调整，北区承担本次验收", evidence=[Quote(quote="不存在的引文"), ref])
    model = SummarySections(discussion=[Claim(content="先同步一下最新情况。", evidence=[Quote(quote="先同步一下最新情况。")])],
                            conclusions=[claim])
    summary, refs, _ = check(raw, item, None, model)
    assert summary.splitlines()[0] == "本次会议主要讨论：先同步一下最新情况。"
    assert summary.splitlines()[1].endswith("：" + claim.content + "。")
    assert any(claim.content in r["anchor_texts"] and r["quote"] == ref.quote for r in refs)


@pytest.mark.parametrize("source,claim", [
    ("决定不做抽奖。", "决定增加抽奖"),
    ("取消采购设备的计划。", "通过采购设备的计划"),
    ("除了备份以外，禁止公开评审记录。", "决定公开评审记录"),
    ("不开放报名，开放资料下载。", "不开放资料下载"),
])
def test_rejected_object_cannot_change_polarity(source, claim):
    item = Candidate(item_type="conclusion", content=claim, owner=None, owner_status="unmentioned",
                     due_date_raw=None, due_date_status="unmentioned", evidence=[Quote(quote=source)])
    _, _, (saved,) = check(source, item, None)
    assert saved["confirmation_source"] == "unconfirmed"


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


def test_only_missing_structured_sections_get_fallback():

    rows = ["展厅迁至北区", "每组最多四人"]
    source = "。\n".join(rows) + "。"
    text, _, segments = prepare(source, 1000)
    items = [Candidate(item_type="conclusion", content=row, owner=None, owner_status="unmentioned",
                       due_date_raw=None, due_date_status="unmentioned", evidence=[Quote(quote=row)]) for row in rows]
    claim = Claim(content="展厅位置调整为北区", evidence=items[0].evidence)
    result = Extraction(summary=SummarySections(conclusions=[claim]), items=items)
    summary, _, _ = verify(result, Grounder(1, text, segments), None)
    assert f"核心结论（共 2 项）：{claim.content}。" in summary.splitlines()


@pytest.mark.parametrize("raw,source,expected", [
    ("周二中午十二点前", "本周二中午十二点前校准温控器。", None),
    ("本周二中午十二点前", "周二中午十二点前校准温控器。", None),
    ("周二中午十二点前", "周二中午十二点前校准温控器。", "2026-12-15 12:00"),
])
def test_deadline_verification_respects_week_qualifier(raw, source, expected):
    item = Candidate(item_type="action_item", content="校准温控器", owner=None, owner_status="unmentioned",
                     due_date_raw=raw, due_date_status="explicit", evidence=[Quote(quote=source)])
    _, _, (saved,) = check(source, item, date(2026, 12, 11))
    assert saved["due_time_display"] == expected


def test_other_unresolved_sentence_does_not_downgrade_decision():
    source = "林兰：库房迁至北区。茶歇安排今天先不定。"
    item = Candidate(item_type="conclusion", content="库房迁至北区", evidence=[Quote(quote=source)],
                     owner=None, owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned")
    _, _, (saved,) = check(source, item, None)
    assert saved["confirmation_source"] == "ai_confirmed"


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


def test_paraphrased_task_uses_model_wording_without_text_overlap():
    item = Candidate(item_type="action_item", content="编制轮岗计划", owner="章颖", owner_status="explicit",
                     due_date_raw=None, due_date_status="unmentioned", evidence=[Quote(quote="我来排一下值日班次。")])
    _, _, (saved,) = check("章颖：我来排一下值日班次。", item, None)
    assert (saved["owner"], saved["content"], saved["confirmation_source"]) == ("章颖", item.content, "ai_confirmed")


def test_assent_comma_before_addressed_owner_is_not_parsed_as_joint_owners():
    transcript = "吴迪：后端接口文档我来整理，尽量写清楚错误码。\n陈教授：没问题，吴迪你负责把接口文档整理出来。"
    item = Candidate(
        item_type="action_item",
        content="吴迪负责整理后端接口文档，并尽量写清错误码。",
        owner="吴迪",
        owner_status="explicit",
        due_date_raw=None,
        due_date_status="unmentioned",
        evidence=[Quote(quote="后端接口文档我来整理，尽量写清楚错误码。"), Quote(quote="没问题，吴迪你负责把接口文档整理出来。")],
    )
    _, _, (saved,) = check(transcript, item, date(2026, 12, 14))
    assert (saved["owner"], saved["owner_status"], saved["confirmation_source"]) == ("吴迪", "explicit", "ai_confirmed")
