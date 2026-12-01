"""跟进会回归：真实发言边界、指派对象及人工保存的审计快照。"""
from datetime import date

import pytest

from app.schemas.llm import Candidate, Claim, Extraction, Quote, SummarySections
from app.services import llm_client
from app.services.transcript import prepare
from app.services.verifier import Grounder, verify
from conftest import BASE, create, data, gen


def checked(raw, content, evidence, *, owner=None, due=None):
    text, _, spans = prepare(raw, 5000)
    candidate = Candidate(item_type="action_item" if owner else "conclusion", content=content,
                          owner=owner, owner_status="explicit" if owner else "unmentioned",
                          due_date_raw=due, due_date_status="explicit" if due else "unmentioned",
                          evidence=[Quote(quote=evidence)])
    _, _, (item,) = verify(Extraction(items=[candidate], summary={}), Grounder(42, text, spans), date(2026, 12, 11))
    return item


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


@pytest.mark.parametrize("task,evidence", [
    ("赵宁将报名人数上限设为60，今天下午六点前检查并发布表单。",
     "明白，四十二是意向人数，不能当成已经报名的人数。你把报名人数上限设成六十，满了之后显示名额已满。"
     "今天下午六点前把表单检查好并发布，先用文字通知配报名链接，最终海报出来后再补发。"),
    ("检查并发布表单",
     "今天下午六点前把表单检查好并发布，先用文字通知配报名链接，最终海报出来后再补发。"),
])
def test_direct_address_and_delivery_without_prior_offer(task, evidence):
    previous = "赵宁：可以。\n还有一个情况：前几天我们在群里发了意向投票，有四十二个人选了想参加，但那不是正式报名。"
    reply = ("明白，四十二是意向人数，不能当成已经报名的人数。你把报名人数上限设成六十，满了之后显示名额已满。"
             "今天下午六点前把表单检查好并发布，先用文字通知配报名链接，最终海报出来后再补发。")
    source = "陈晨：草稿现在能打开看吗？\n" + previous + "\n陈晨：" + reply
    item = checked(source, task, evidence,
                   owner="赵宁", due="今天下午六点前")
    assert (item["owner"], item["owner_status"], item["confirmation_source"], item["due_time_display"]) == (
        "赵宁", "explicit", "ai_confirmed", "2026-12-11 18:00")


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
    item = checked(previous + "\n主持：" + reply, "核对清单", reply, owner="吴芳")
    assert (item["owner"] == "吴芳") is ok
    assert (item["confirmation_source"] == "ai_confirmed") is ok


def test_topic_fronted_joint_assignment_preserves_all_owners():
    source = "周明：签到台和现场引导，陈雪和许涛一起负责，明天上午十点前把排班表交给我。另外直播先不做。"
    item = checked(source, "陈雪和许涛明天上午十点前将排班表交给周明",
                   "签到台和现场引导，陈雪和许涛一起负责，明天上午十点前把排班表交给我。",
                   owner="陈雪、许涛", due="明天上午十点前")
    assert (item["owner"], item["owner_status"], item["confirmation_source"], item["due_time_display"]) == (
        "陈雪、许涛", "explicit", "ai_confirmed", "2026-12-12 10:00")


@pytest.mark.parametrize("reply,ok", [
    ("好，我发你。", True), ("行，麻烦你了。", True), ("可以，我马上发给你。", True),
    ("太好了。", True), ("辛苦了！", True), ("好，我自己来检查页面。", False),
    ("好，我发你。不过改由陈平检查页面。", False),
    ("好，我发你。不过页面检查今天先不定。", False), ("好，不过改由陈平负责检查页面。", False),
])
def test_short_assent_recovers_only_actual_reply(reply, ok):
    offer = "我可以先帮你检查一遍页面，手机上有些表单文字会挤在一起。"
    source = "王悦：" + offer + "二维码等表单正式发布后再放进海报。\n赵宁：" + reply + "还有一个选项，现在是必填。"
    item = checked(source, "王悦协助检查页面在手机上的显示", offer, owner="王悦")
    assert (item["owner"] == "王悦") is ok
    assert (item["confirmation_source"] == "ai_confirmed") is ok
    if ok:
        assert [r["segment_index"] for r in item["source_refs"]] == [0, 1]
        assert item["source_refs"][1]["quote"] == "赵宁：" + reply


@pytest.mark.parametrize("source,content,ok", [
    ("四十二是意向人数，不能当成已经报名的人数。", "四十二仅为意向人数，不能当作已报名人数。", True),
    ("预算还是一千二百元，没有调整。", "预算维持一千二百元不变。", True),
    ("没有同意提供礼品。", "不同意提供礼品。", True),
    ("宣传中不要写有礼品。", "宣传中不写有礼品。", True),
    ("不提供礼品。", "提供礼品。", False),
    ("决定发布报名表。", "决定不发布报名表。", False),
    ("没有调整预算，照常提供发票。", "不提供发票。", False),
    ("不提供礼品卡，提供礼品袋。", "不提供礼品袋。", False),
    ("预算提高至一千二百元。", "预算一千二百元不变。", False),
])
def test_negation_paraphrases_keep_the_object_and_polarity(source, content, ok):
    item = checked(source, content, source)
    assert (item["confirmation_source"] == "ai_confirmed") is ok


@pytest.mark.parametrize("text", ["不变", "不同", "不仅", "不止", "不少", "不低于", "不超过", "不限于", "不再调整"])
def test_static_wording_is_not_a_prohibition(text):
    claim = f"规则{text}。"
    assert checked(claim, claim, claim)["evidence_status"] == "verified"


def test_add_pending_action_confirm_and_audit(client, monkeypatch):
    source = "陈晨：活动场地改为教二楼301。要检查入口。"
    clue = Quote(quote="活动场地改为教二楼301。")
    decision = Candidate(content="地点改到教二楼301", item_type="conclusion", owner=None, owner_status="unmentioned",
                         due_date_raw=None, due_date_status="unmentioned", evidence=[clue])
    sections = SummarySections(conclusions=[Claim(content="活动场地改为教二楼301", evidence=[clue])])
    monkeypatch.setattr(llm_client, "extract", lambda *_: Extraction(items=[decision], summary=sections))
    mid = create(client, source)["id"]
    current = data(gen(client, mid))
    url = f"/api/v1/minutes/{current['id']}"
    original = current

    def save(**body):
        nonlocal current
        old = current
        current = data(client.patch(url, json={"revision_no": old["revision_no"], **body}))
        entry = data(client.get(f"{BASE}/{mid}/audit-logs"))[0]
        assert (entry["before_json"], entry["after_json"]) == (old, current)
        assert data(client.get(f"{BASE}/{mid}/minutes")) == current
        return current

    refs = original["conclusions"][0]["source_refs"]
    save(items=[{"id": current["conclusions"][0]["id"], "content": "核实新场地"},
                {"item_type": "action_item", "content": "检查入口", "confirmation_source": "unconfirmed"},
                {"item_type": "action_item", "content": "核对地点", "source_refs": refs, "confirmation_source": "unconfirmed"}])
    assert current["summary_needs_regenerate"] and current["summary"] == original["summary"]
    assert current["summary_source_refs"] == original["summary_source_refs"]
    assert not current["action_items"]
    manual, sourced = current["pending_items"]
    assert [(i["confirmation_source"], i["confidence"], i["evidence_status"]) for i in (manual, sourced)] == [
        ("unconfirmed", 100, "manual"), ("unconfirmed", 100, "verified")]

    save(items=[{"id": sourced["id"], "confirm": True}])
    assert current["summary_needs_regenerate"] and current["summary"] == original["summary"]
    saved, = current["action_items"]
    assert (saved["id"], saved["confirmation_source"], saved["confidence"]) == (sourced["id"], "manual_confirmed", 100)
    assert current["summary_source_refs"] == original["summary_source_refs"]
    old_summary, old_refs = current["summary"], current["summary_source_refs"]
    save(items=[{"id": sourced["id"], "content": "复查新入口"}, {"id": manual["id"], "confirm": True}])
    assert current["summary"] == old_summary
    assert current["summary_source_refs"] == old_refs
    save(delete_item_ids=[sourced["id"], manual["id"]])
    assert current["summary"] == original["summary"]
    assert current["summary_source_refs"] == original["summary_source_refs"]


def test_explicit_confirmation_overrides_new_pending_flag(client):
    mid = create(client, "会议时间：周四。")["id"]
    saved = data(gen(client, mid))
    saved = data(client.patch(f"/api/v1/minutes/{saved['id']}", json={"revision_no": saved["revision_no"],
                      "summary": "人工保留的摘要。", "items": [{"item_type": "action_item", "content": "核对清单",
                      "confirmation_source": "unconfirmed", "confirm": True}]}))
    item, = saved["action_items"]
    assert item["confirmation_source"] == "manual_confirmed" and not saved["pending_items"]
    after = data(client.patch(f"/api/v1/minutes/{saved['id']}", json={"revision_no": saved["revision_no"],
                 "items": [{"id": item["id"], "content": "校对清单"}]}))
    assert after["summary"] == saved["summary"] and after["summary_source_refs"] == saved["summary_source_refs"]


@pytest.mark.parametrize("source,claim,ok", [
    ("预算还是一千二百元，没有调整。", "预算维持1200元不变。", True),
    ("上限设成六十，额满即止。", "上限设为61人。", False),
    ("不提供点心。", "不提供礼物。", False),
    ("日程没有调整，但经费有所增加。", "经费不变。", False),
    ("预算维持一千二百元不变。", "会议决定调整预算。", False),
    ("这份记录是报名名单。", "这份记录不是报名名单。", False),
    ("资料还没有发布。", "资料已经发布。", False),
])
def test_partial_word_overlap_is_not_enough_for_unrelated_facts(source, claim, ok):
    item = checked(source, claim, source)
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


def test_offline_generation_keeps_listener_with_delivery(client):
    directive = "你把报名人数上限设成六十。今天下午六点前检查并发布表单。"
    mid = create(client, "赵宁：可以。\n还有一个情况：有四十二个人有意向。\n陈晨：" + directive, meeting_date="2026-12-11")["id"]
    task, = data(gen(client, mid))["action_items"]
    assert (task["owner"], task["due_time_display"], task["confirmation_source"]) == (
        "赵宁", "2026-12-11 18:00", "ai_confirmed")
    assert task["source_refs"][-1]["quote"] == directive
