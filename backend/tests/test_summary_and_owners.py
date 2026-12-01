"""不同会议的主题、决定与协作分工均须能回到各自的原话。"""
from datetime import date

import pytest

from app.schemas.llm import Candidate, Claim, Extraction, Quote
from app.services.mock_extractor import extract_owner, mock_extract
from app.services.transcript import prepare
from app.services.verifier import Grounder, verify


def candidate(kind, content, quote, owner=None):
    return Candidate(item_type=kind, content=content, evidence=[quote], confidence=96,
                     owner=owner, owner_status="explicit" if owner else "unmentioned",
                     due_date_raw=None, due_date_status="unmentioned")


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
    task = candidate("action_item", content, Quote(quote=body, segment_index=0), owner)
    if "下周二" in content:
        task.due_date_raw, task.due_date_status = "下周二下午六点前", "explicit"
    summary, refs, (item,) = verify(Extraction(summary=[], items=[task]), Grounder(1, text, segments), date(2026, 12, 1))
    assert (item["owner"], item["owner_status"], item["confirmation_source"]) == (expected, "explicit", "ai_confirmed")
    if task.due_date_raw:
        assert item["due_time_display"] == "2026-12-08 18:00"
    assert all(text[r["char_start"]:r["char_end"]] == r["quote"] for r in refs)


@pytest.mark.parametrize("source,reported", [
    ("周凯负责清点库存，邱敏负责联系供货商。", "周凯、邱敏"),
    ("周凯负责清点库存。", "周凯、许悦"),
    ("周凯负责清点库存，随后将清单发给许悦。", "周凯、许悦"),
])
def test_unverified_coowner_keeps_real_owner_and_requires_review(source, reported):
    text, _, segments = prepare("主持：" + source, 1000)
    result = Extraction(summary=[], items=[candidate("action_item", "清点库存", Quote(quote=source), reported)])
    _, _, (item,) = verify(result, Grounder(3, text, segments), None)
    assert (item["owner"], item["owner_status"], item["evidence_status"], item["confirmation_source"]) == (
        "周凯", "explicit", "needs_review", "unconfirmed")


@pytest.mark.parametrize("body,expected", [
    ("李航，你负责准备转接头，并和赵宁一起测试设备。", "李航、赵宁"),
    ("由王悦和赵宁一起负责整理资料。", "王悦、赵宁"),
    ("刘清、方兰负责核对预算。", "刘清、方兰"),
    ("Alice and Bob will prepare the demo.", "Alice、Bob"),
])
def test_mock_keeps_joint_assignment_as_one_task(body, expected):
    assert extract_owner(body, "主持") == (expected, "explicit")
    text, _, spans = prepare("主持：" + body, 1000)
    _, _, (item,) = verify(mock_extract(spans), Grounder(1, text, spans), None)
    assert (item["owner"], item["evidence_status"]) == (expected, "verified")


def test_summary_keeps_supported_overview_and_covers_distinct_items():
    overview = "先同步交付进展，再核对人员安排"
    decisions = ["展厅改为东楼，人数上限从80改为60", "报名名单仅供内部核验，不得对外公布",
                 "本次不做全程录像和回放", "交通预算封顶3000元", "开场改在上午"]
    actions = [("李航", "下周一确认嘉宾是否到场"), ("王悦", "修改海报地点和人数"), ("林欣", "准备现场物料")]
    bodies = [overview, *decisions, *(name + "负责" + task for name, task in actions)]
    text, _, spans = prepare("\n".join(f"记录{i}：{s}。" for i, s in enumerate(bodies)), 2000)
    refs = [Quote(quote=b, segment_index=i) for i, b in enumerate(bodies)]
    items = [candidate("conclusion", s, r) for s, r in zip(decisions, refs[1:])]
    items.extend(candidate("action_item", n + "负责" + t, r, n) for (n, t), r in zip(actions, refs[6:]))
    missing = Quote(quote="原文没有这句话。")
    claims = [Claim(content="本次会议主要讨论内容：" + overview, evidence=[refs[0], missing]),
              Claim(content="本次会议主要讨论内容：拨款900万元扩建展厅。", evidence=[refs[0], missing]),
              Claim(content="核心结论概况：" + decisions[1], evidence=[refs[2]]),
              Claim(content="主要待办概况：嘉宾是否到场待下周一确认。", evidence=[refs[6]])]
    summary, sources, _ = verify(Extraction(summary=claims,items=items), Grounder(1, text, spans), date(2026,12,1))
    discussion, core, tasks, *other = summary.splitlines()
    assert discussion == "本次会议主要讨论：" + overview + "。"
    assert "900万" not in summary and decisions[0] in core and decisions[1] in core
    assert 3 <= len(core.split("：")[1].split("；")) <= 4
    assert all(decision not in "".join(other) for decision in decisions)
    assert "李航嘉宾" not in tasks and all(n in tasks and t in tasks for n, t in actions)
    assert all(a in summary for r in sources for a in r["anchor_texts"])
    assert any(overview in r["anchor_texts"] and r["segment_index"] == 0 for r in sources)


@pytest.mark.parametrize("opening", ["今天过一下设备验收进展。", "先同步一下库存盘点情况。", "核对一下本季度排班安排。"])
def test_review_opening_is_used_when_model_omits_discussion(opening):
    text, _, spans = prepare(f"主持：各位好。{opening}\n陈晨：轮岗改为双周一次。", 1000)
    task = candidate("conclusion", "轮岗改为双周一次", Quote(quote="轮岗改为双周一次"))
    summary, refs, _ = verify(Extraction(summary=[], items=[task]), Grounder(1, text, spans), None)
    assert summary.splitlines()[0] == "本次会议主要讨论：" + opening
    assert any(r["segment_index"] == 0 and opening.rstrip("。") in r["anchor_texts"] for r in refs)


def test_without_opening_discussion_uses_verified_topics():
    text, _, spans = prepare("主持：值班频率改为每月一次。\n方兰：我负责整理客户反馈。", 1000)
    items = [candidate("conclusion", "值班频率改为每月一次", Quote(quote="值班频率改为每月一次。")),
             candidate("action_item", "整理客户反馈", Quote(quote="我负责整理客户反馈。"), "方兰")]
    summary, refs, _ = verify(Extraction(summary=[], items=items), Grounder(1, text, spans), None)
    overview = summary.splitlines()[0]
    assert "值班频率" in overview and "客户反馈" in overview and "每月一次" not in overview
    assert {r["segment_index"] for r in refs if any(a in overview for a in r["anchor_texts"])} == {0, 1}


def test_standalone_restriction_recovers_subject_from_verified_decision():
    decision = "供应商报价仅供财务核验，暂不对外公布"
    text, _, spans = prepare("主持：" + decision + "。", 500)
    quote = Quote(quote=decision, segment_index=0)
    claims = [Claim(content="核心结论概况：暂不对外公布。", evidence=[quote]),
              Claim(content="其他重要信息：暂不对外公布。", evidence=[quote])]
    summary, refs, _ = verify(Extraction(items=[candidate("conclusion", decision, quote)], summary=claims),
                              Grounder(1, text, spans), None)
    assert "核心结论（共 1 项）：" + decision + "。" in summary
    assert "其他重要信息：" not in summary
    assert all("暂不对外公布" != anchor for r in refs for anchor in r["anchor_texts"])


@pytest.mark.parametrize("body,content,owner,expected", [
    ("周凯负责筹备验收，并通知林敏和刘清确认参会时间。", "周凯负责筹备验收，并通知林敏和刘清确认参会时间。", "周凯", "周凯"),
    ("Alice will share the audit report with Bob.", "share the audit report", "Alice and Bob", "Alice"),
    ("先由王悦、赵宁共同检查设备。", "检查设备", "王悦、赵宁", "王悦、赵宁"),
    ("请林涛负责核对订单，不要与陈平一起处理。", "核对订单", "林涛、陈平", "林涛"),
])
def test_only_executors_of_this_task_are_included(body, content, owner, expected):
    text, _, spans = prepare("主持：" + body, 1000)
    task = candidate("action_item", content, Quote(quote=body), owner)
    _, _, (item,) = verify(Extraction(items=[task], summary=[]), Grounder(1,text,spans), None)
    assert item["owner"] == expected
    assert item["confirmation_source"] == ("unconfirmed" if owner in ("Alice and Bob", "林涛、陈平") else "ai_confirmed")


def test_split_owners_normalizes_input_order_and_english_names():
    from app.services.verifier import split_owners

    assert split_owners(" 陆明、林灵,方敏，周宁/刘华和陆明与林灵及周宁跟刘华 ") == ["陆明","林灵","方敏","周宁","刘华"]
    assert split_owners("Andy Anderson and Mary Chen") == ["Andy Anderson", "Mary Chen"]
    assert split_owners(None) == []


def test_full_assignment_with_followup_instruction_keeps_both_owners():
    body = ("李航，你负责准备转接头，并和赵宁一起测投影、声音和网络。下周二下午六点前完成。"
            "测试时尽量用和嘉宾相同接口的电脑，别只确认投影能亮就算通过。")
    text, _, spans = prepare("陈晨：" + body, 1000)
    task = candidate("action_item", "李航负责准备转接头，并和赵宁一起测试投影、声音和网络，下周二下午六点前完成，"
                     "尽量用和嘉宾相同接口的电脑进行测试。", Quote(quote=body), "李航、赵宁")
    task.due_date_raw, task.due_date_status = "下周二下午六点前", "explicit"
    _, _, (item,) = verify(Extraction(summary=[], items=[task]), Grounder(1,text,spans), date(2026,12,1))
    assert (item["owner"], item["due_time_display"], item["confirmation_source"]) == (
        "李航、赵宁", "2026-12-08 18:00", "ai_confirmed")


def test_mock_joint_review_round_trips_through_api(client):
    from conftest import BASE, create, data, gen

    mid = create(client, "主持：今天复盘值班安排。\n方兰：我和陆明一起核对换班记录。")["id"]
    generated = data(gen(client, mid))
    task, = generated["action_items"]
    assert (task["owner"], task["owner_status"]) == ("方兰、陆明", "explicit")
    saved = data(client.patch(f"/api/v1/minutes/{generated['id']}", json={
        "revision_no":generated["revision_no"], "items":[{"id":task["id"],"confirm":True}]}))
    assert saved == data(client.get(f"{BASE}/{mid}/minutes"))
    assert saved["action_items"][0]["owner"] == "方兰、陆明"


def test_partial_summary_evidence_cannot_smuggle_an_unrelated_topic():
    text, _, spans = prepare("主持：本周核对物资交接记录。", 1000)
    claim = Claim(content="本次会议主要讨论：核对物资交接记录，竞标海外油田。",
                  evidence=[Quote(quote="本周核对物资交接记录。"), Quote(quote="完全不存在的另一段话。")])
    summary, refs, _ = verify(Extraction(summary=[claim], items=[]), Grounder(1,text,spans), None)
    assert "物资交接记录" in summary and "海外油田" not in summary
    assert len(refs) == 1


def test_combined_decision_keeps_both_subjects_and_one_anchor():
    decision = "排班调整为双周轮换，郑敏负责的值班室保持开放"
    text, _, spans = prepare("主持：" + decision + "。", 500)
    ref = Quote(quote=decision, segment_index=0)
    summary, refs, _ = verify(Extraction(items=[candidate("conclusion", decision, ref)],
                                         summary=[Claim(content="核心结论概况：" + decision, evidence=[ref])]),
                              Grounder(1,text,spans), None)
    assert summary.splitlines()[1].endswith("：" + decision + "。")
    assert decision in refs[0]["anchor_texts"]


def test_different_joint_assignment_in_the_same_quote_is_not_proof():
    body = "文案由周凯负责，海报由陈平和王悦共同制作。"
    text, _, spans = prepare("主持：" + body, 500)
    candidate_item = candidate("action_item", "制作文案", Quote(quote=body), "周凯、陈平")
    _, _, (item,) = verify(Extraction(items=[candidate_item], summary=[]), Grounder(1,text,spans), None)
    assert item["owner"] == "周凯" and item["evidence_status"] == "needs_review"


def test_only_reported_owners_are_checked_even_in_a_long_list():
    names = ["A" + "a" * 85, "B" + "b" * 85, "C" + "c" * 85]
    body = " and ".join(names) + " will prepare the budget."
    text, _, spans = prepare("主持：" + body, 1000)
    task = candidate("action_item", body, Quote(quote=body), names[0])
    _, _, (item,) = verify(Extraction(summary=[], items=[task]), Grounder(1,text,spans), None)
    assert item["content"] == body and item["source_refs"][0]["quote"] == body
    assert (item["owner"], item["owner_status"], item["evidence_status"]) == (names[0], "explicit", "verified")


@pytest.mark.parametrize("quoted", ["不要叫上陈平负责整理清单。", "叫上陈平负责整理清单。"])
def test_negated_coassignment_is_checked_in_its_original_sentence(quoted):
    text, _, spans = prepare("主持：林涛负责整理清单。不要叫上陈平负责整理清单。", 500)
    task = candidate("action_item", "整理清单", Quote(quote="林涛负责整理清单。"), "林涛、陈平")
    task.evidence.append(Quote(quote=quoted))
    _, _, (item,) = verify(Extraction(items=[task], summary=[]), Grounder(1,text,spans), None)
    assert item["owner"] == "林涛" and item["confirmation_source"] == "unconfirmed"
