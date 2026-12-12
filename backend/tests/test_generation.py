"""纪要生成、并发控制、局部再生成及人工编辑。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from app.core.errors import AppError
from app.db.base import utcnow
from app.models import Minutes, MinutesItem
from app.schemas.llm import Candidate, Claim, Extraction, Quote
from app.services import llm_client
from app.services.transcript import prepare
from app.services.grounder import Grounder
from conftest import BASE, create, data, err, gen
import json
import pytest
from sqlalchemy import select
from test_provider import reply, use_fake


def test_p1_10_failed_first_and_saved_regeneration(client, monkeypatch):
    mid = create(client, "王悦负责整理材料。", participants=["王悦", "李华"])["id"]
    base = f"{BASE}/{mid}"
    normal = llm_client.extract
    def failure(*_):
        raise AppError(504,50401,"模拟超时")
    monkeypatch.setattr(llm_client,"extract",failure)
    err(gen(client,mid),504,50401)
    assert data(client.get(base+"/minutes"))["status"] == "failed"
    monkeypatch.setattr(llm_client,"extract",normal)
    old = data(gen(client,mid))
    err(gen(client,mid,mode="regenerate"),409,40908)
    data(client.post(base+"/documents",json={"raw_text":"李华负责更新计划。","confirm_overwrite":True}))
    monkeypatch.setattr(llm_client,"extract",failure)
    err(gen(client,mid,mode="regenerate",confirm_overwrite=True),504,50401)
    saved = data(client.get(base+"/minutes"))
    assert saved["action_items"] == old["action_items"] and saved["summary"] == old["summary"]
    assert saved["document_id"] == old["document_id"] and saved["needs_regenerate"]
    assert saved["status"] == "saved" and saved["revision_no"] == old["revision_no"]
    rid = saved["id"]
    assert client.get(f"/api/v1/minutes/{rid}/export?format=md").status_code == 200
    data(client.patch(f"/api/v1/minutes/{rid}",json={"revision_no":1,"summary":"改过的旧稿"}))
    monkeypatch.setattr(llm_client,"extract",normal)
    new = data(gen(client,mid,mode="regenerate",confirm_overwrite=True))
    assert new["document_id"] != old["document_id"] and new["revision_no"] == 3 and not new["needs_regenerate"]
    assert new["action_items"][0]["owner"] == "李华"
    assert data(client.get(base))["allocation_revision"] == 1
    assert data(client.get(base+"/audit-logs"))[0]["action"] == "regenerate_overwrite"
    with client.app.state.db.read() as session:
        assert session.get(MinutesItem,old["action_items"][0]["id"]).deleted_at


def test_p1_11_concurrent_writer_and_late_reply(client, monkeypatch):
    mid = create(client, "王悦负责整理报告。")["id"]
    base = f"{BASE}/{mid}"
    old = data(gen(client,mid))
    ready, release = Event(), Event()
    normal = llm_client.extract
    def block(*args):
        ready.set()
        assert release.wait(10)
        return normal(*args)
    monkeypatch.setattr(llm_client,"extract",block)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(gen,client,mid,mode="regenerate",confirm_overwrite=True)
        try:
            assert ready.wait(10)
            err(gen(client,mid),409,40902)
            err(client.patch(base,json={"title":"生成中编辑"}),409,40902)
            err(client.post(base+"/documents",json={"raw_text":"改稿"}),409,40902)
            err(client.patch(f"/api/v1/minutes/{old['id']}",json={"revision_no":1}),409,40902)
            busy = data(client.get(base+"/minutes"))
            assert busy["status"] == "generating" and busy["action_items"] == old["action_items"]
            # 独立写事务能在模型等待期间完成。推进租约时钟，模拟原进程超时。
            with client.app.state.db.write() as session:
                row = session.get(Minutes,old["id"])
                assert row.generation_attempt_id and row.source_content_hash and row.target_document_id == old["document_id"]
                row.lease_expires_at = utcnow()-timedelta(seconds=1)
            monkeypatch.setattr(llm_client,"extract",normal)
            data(client.post(base+"/documents",json={"raw_text":"李红负责制作表格。","confirm_overwrite":True}))
            new = data(gen(client,mid,mode="regenerate",confirm_overwrite=True))
        finally:
            release.set()
        err(pending.result(timeout=10),409,40901)
    assert data(client.get(base+"/minutes")) == new


def test_p1_11_three_gates_and_manual_review(client, monkeypatch):
    mid = create(client,"王悦提议抽奖，陈晨说今天不定。\n需要整理预算。\n其他讨论。")["id"]
    prop = Quote(quote="王悦提议抽奖",segment_index=0)
    task = Quote(quote="需要整理预算。",segment_index=1)
    def candidate(text, q, **kw):
        attrs = dict(item_type="action_item",content=text,evidence=[q],owner="王悦",owner_status="explicit",
                     due_date_raw=None,due_date_status="unmentioned")
        return Candidate(**(attrs|kw))
    result = Extraction(summary=[Claim(content="王悦提议抽奖",evidence=[prop])],items=[
        candidate("决定抽奖",prop,item_type="conclusion"), candidate("整理预算",task),
        candidate("修复航天飞机",Quote(quote="没有这句话")),
        candidate("需要整理预算",task,owner="王悦",owner_status="unmentioned",due_date_raw="明天",low_confidence=True),
        candidate("整理预算。",task,owner=None,owner_status="explicit",due_date_raw="明天",due_date_status="explicit")])
    monkeypatch.setattr(llm_client,"extract",lambda *_:result)
    out = data(gen(client,mid))
    assert not out["conclusions"] and not out["action_items"]
    pending = out["pending_items"]
    assert len(pending) == 5 and all(i["confirmation_source"] == "unconfirmed" for i in pending)
    question, = [i for i in pending if i["item_type"] == "question"]
    assert question["owner"] is None and question["confidence"] <= 75
    a, = [i for i in pending if i["content"] == "需要整理预算"]
    assert a["owner"] is None and a["due_date_raw"] is None and a["review_hint"]
    reviewed, = [i for i in pending if i["content"] == "整理预算"]
    assert reviewed["owner_status"] == "tbd" and reviewed["owner"] is None
    other, = [i for i in pending if i["content"] == "整理预算。"]
    assert other["due_date_status"] == "tbd" and other["due_date"] is None
    saved = data(client.patch(f"/api/v1/minutes/{out['id']}",json={"revision_no":1,
        "items":[{"id":reviewed["id"],"source_refs":a["source_refs"],"confirm":True}]}))
    assert any(i["id"] == reviewed["id"] and i["evidence_status"] == "verified" for i in saved["action_items"])


def test_trace_unique_normalized_fuzzy_and_index():
    text, _, spans = prepare("王悦：项目，今天启动！\n陈晨：重复。\n李航：重复。\n需要整理一份完整预算报告。",100)
    g = Grounder(7,text,spans)
    assert g.match(Quote(quote="重复。")) is None
    exact = g.match(Quote(quote="重复。",segment_index=2))
    normalized = g.match(Quote(quote="项目今天启动",segment_index=0))
    fuzzy = g.match(Quote(quote="需要整理一项完整预算报告。",segment_index=2))
    for ref, level in [(exact,"exact"),(normalized,"normalized"),(fuzzy,"fuzzy")]:
        assert ref["match_level"] == level
        assert text[ref["char_start"]:ref["char_end"]] == ref["quote"]
    assert prepare(text,100)[2] == spans


def test_confidence_routing_order_and_confirmation(client, monkeypatch):
    claims = [
        ("conclusion", "报名表只收一种联系方式。", 85), ("action_item", "王悦负责整理预算。", 85),
        ("question", "报名渠道有两种。", 96), ("conclusion", "优先申请报告厅。", 84),
        ("action_item", "赵宁负责联系场地。", 83), ("question", "明天安排报名。", 68),
        ("question", "需要整理一份完整预算报告。", 99),
        ("conclusion", "材料已经提交。", 99)]
    mid = create(client, "\n".join(s for _,s,_ in claims[:-1]))["id"]
    def extract(*_):
        items = [Candidate(item_type=k, content=s, confidence=n, owner=s[:2] if k=="action_item" else None,
                           owner_status="explicit" if k=="action_item" else "unmentioned",
                           due_date_raw=None, due_date_status="unmentioned",
                           evidence=[Quote(quote=s.replace("一份完整","一项完整"),segment_index=i)])
                 for i,(k,s,n) in enumerate(claims)]
        return Extraction(summary=[Claim(content=claims[0][1], evidence=items[0].evidence)], items=items)
    monkeypatch.setattr(llm_client, "extract", extract)
    minutes = data(gen(client, mid))
    for key in ("conclusions", "action_items"):
        official, = minutes[key]
        assert (official["confidence"], official["confirmation_source"]) == (85, "ai_confirmed")
    pending = minutes["pending_items"]
    assert [(i["confidence"], i["review_hint"]) for i in pending] == [
        (68,"建议优先检查"), (75,"建议优先检查"), (83,"建议优先检查"), (84,"建议优先检查"),
        (99,"建议优先检查"), (96,None)]
    assert all(i["confirmation_source"] == "unconfirmed" for i in pending)
    url = f"/api/v1/minutes/{minutes['id']}"
    edited = data(client.patch(url, json={"revision_no":1, "items":[{"id":pending[0]["id"],"content":"改后的议题",
                                                                     "source_refs":pending[0]["source_refs"]}]}))
    assert edited["pending_items"][0]["id"] == pending[0]["id"]
    assert edited["pending_items"][0]["review_hint"] == "建议优先检查"
    confirmations = [{"id":i["id"], **({"confirm":True} if n%2 else {"confirmation_source":"manual_confirmed"})}
                     for n,i in enumerate(pending)]
    saved = data(client.patch(url, json={"revision_no":2, "items":confirmations}))
    assert not saved["pending_items"] and len(saved["conclusions"]) == 6 and len(saved["action_items"]) == 2
    promoted = [i for i in saved["action_items"]+saved["conclusions"] if i["id"] in {p["id"] for p in pending}]
    assert all(i["confidence"] == 100 and i["review_hint"] is None and i["confirmation_source"]=="manual_confirmed"
               and i["evidence_status"] == ("verified" if i["source_refs"] else "manual") for i in promoted)


def regenerate(client, mid, scope, **kwargs):
    return gen(client, mid, mode="regenerate", scope=scope, confirm_overwrite=True, **kwargs)


def stored_rows(client, minutes):
    with client.app.state.db.read() as session:
        rows = session.scalars(select(MinutesItem).where(MinutesItem.minutes_id == minutes["id"]).order_by(MinutesItem.id))
        return [{c.name: getattr(row, c.name) for c in MinutesItem.__table__.columns} for row in rows]


@pytest.mark.parametrize("scope", ["items", "summary"])
def test_partial_generation_requires_saved_minutes_and_confirmation(client, scope):
    mid = create(client, "主持：李航负责准备材料。")["id"]
    err(gen(client, mid, scope=scope), 422, 42200)
    assert regenerate(client, mid, scope).status_code == 409
    first = data(gen(client, mid))
    err(gen(client, mid, mode="regenerate", scope=scope), 409, 40908)
    err(gen(client, mid, mode="ensure", scope=scope), 422, 42200)
    assert data(client.get(f"{BASE}/{mid}/minutes")) == first


def test_scopes_keep_snapshots_flags_history_and_citations(client):
    raw = "李航负责整理预算。\n决定保留现场签到。\n是否采购扩音器？"
    mid = create(client, raw, participants=["李航", "郑琳"])["id"]
    base = f"{BASE}/{mid}"
    first = data(gen(client, mid))
    task, = first["action_items"]
    url = f"/api/v1/minutes/{first['id']}"
    assert not first["needs_regenerate"] and not first["summary_needs_regenerate"]
    saved = data(client.patch(url, json={"revision_no": first["revision_no"], "items": [
        {"id": task["id"], "owner": "", "confirm": True},
        {"item_type": "action_item", "owner": "周凯", "content": "整理新提纲"},
    ], "delete_item_ids": [i["id"] for i in first["pending_items"]]}))
    assert saved["summary"] == first["summary"] and saved["summary_source_refs"] == first["summary_source_refs"]
    assert saved["summary_needs_regenerate"]
    data(client.patch(base, json={"title": "预算核查"}))
    current = data(client.get(base + "/minutes"))
    assert current["revision_no"] == saved["revision_no"] + 1
    assert current["summary_needs_regenerate"] and current["summary"].startswith("会议主题：预算核查\n")
    changed = data(client.post(base + "/documents", json={"raw_text": "议题已经调整。\n" + raw, "confirm_overwrite": True}))
    before = stored_rows(client, saved)
    allocation = data(client.get(base))["allocation_revision"]

    summary = data(regenerate(client, mid, "summary"))
    assert (summary["revision_no"], summary["document_id"]) == (current["revision_no"] + 1, first["document_id"])
    assert summary["needs_regenerate"] and not summary["summary_needs_regenerate"]
    assert stored_rows(client, saved) == before and data(client.get(base))["allocation_revision"] == allocation
    assert "李航" not in summary["summary"] and "扩音器" not in summary["summary"]
    assert "整理预算" in summary["summary"] and "周凯负责整理新提纲" in summary["summary"]
    assert summary["summary_source_refs"]
    for ref in summary["summary_source_refs"]:
        assert ref["document_id"] == changed["id"]
        assert ref["quote"] == changed["normalized_text"][ref["char_start"]:ref["char_end"]]
        assert all(t in summary["summary"] for t in ref["anchor_texts"])
    assert data(client.get(base + "/audit-logs"))[0]["action"] == "regenerate_summary"
    manual = data(client.patch(url, json={"revision_no": summary["revision_no"], "summary": summary["summary"],
                                          "summary_source_refs": summary["summary_source_refs"]}))
    assert not manual["summary_needs_regenerate"]

    next_doc = data(client.post(base + "/documents", json={"raw_text": "郑琳负责准备说明书。", "confirm_overwrite": True}))
    items = data(regenerate(client, mid, "items"))
    assert items["revision_no"] == manual["revision_no"] + 1 and items["document_id"] == next_doc["id"]
    assert (items["summary"], items["summary_source_refs"]) == (manual["summary"], manual["summary_source_refs"])
    assert not items["needs_regenerate"] and items["summary_needs_regenerate"]
    assert data(client.get(base))["allocation_revision"] == allocation + 1
    assert [i["owner"] for i in items["action_items"]] == ["郑琳"]
    assert all(i["id"] != task["id"] for i in items["action_items"])
    log = data(client.get(base + "/audit-logs"))[0]
    assert log["action"] == "regenerate_items" and log["after_json"] == items
    # 再次提交保留的摘要出处仍能回查中间版本，不能按最新事项文档的坐标重切。
    refreshed = data(client.patch(url, json={"revision_no": items["revision_no"], "summary": items["summary"],
        "summary_source_refs": items["summary_source_refs"], "items": [{"id": items["action_items"][0]["id"], "confirm": True}]}))
    assert refreshed["summary_source_refs"] == manual["summary_source_refs"] and not refreshed["summary_needs_regenerate"]
    all_new = data(gen(client, mid, mode="regenerate", confirm_overwrite=True))
    assert all_new["revision_no"] == refreshed["revision_no"] + 1
    assert not all_new["needs_regenerate"] and not all_new["summary_needs_regenerate"]
    assert "郑琳" in all_new["summary"] and all_new["summary_source_refs"][0]["document_id"] == next_doc["id"]
    assert data(client.get(base + "/audit-logs"))[0]["action"] == "regenerate_overwrite"


@pytest.mark.parametrize("two_windows", [False, True])
def test_summary_provider_receives_current_cards_and_discards_stale_assignments(client, config, monkeypatch, two_windows):
    raw = "李航负责整理预算。\n预算上限需要讨论。"
    mid = create(client, raw, participants=["李航"])["id"]
    first = data(gen(client, mid))
    saved = data(client.patch(f"/api/v1/minutes/{first['id']}", json={"revision_no": first["revision_no"],
        "items": [{"id": first["action_items"][0]["id"], "owner": "沈佳"}, {"item_type":"question", "content":"是否增加场次"}]}))
    obsolete = {"content": "李航负责整理预算", "evidence": [{"segment_index": 0, "quote":"李航负责整理预算。"}]}
    discussion = {"content": "讨论预算上限", "evidence": [{"segment_index": 1, "quote":"预算上限需要讨论。"}]}
    responses = [{"discussion": [discussion], "actions": [obsolete]}]
    if two_windows:
        monkeypatch.setattr(llm_client, "CHUNK_CHARS", 11)
        responses = [{"actions": [obsolete]}, {"discussion": [discussion]}]
    calls = use_fake(monkeypatch, config, [reply(json.dumps(r)) for r in responses])
    before = stored_rows(client, saved)
    result = data(regenerate(client, mid, "summary", guidance="突出预算限制"))
    assert len(calls) == len(responses)
    payloads = [json.loads(call["messages"][1]["content"]) for call in calls]
    assert [s["text"] for p in payloads for s in p["segments"]] == raw.splitlines()
    for payload in payloads:
        assert payload["user_guidance"] == "突出预算限制"
        assert {c["id"] for c in payload["saved_items"]} == {c["id"] for key in ("action_items","conclusions","pending_items") for c in saved[key]}
    assert stored_rows(client, saved) == before
    assert "沈佳负责整理预算" in result["summary"] and "讨论预算上限" in result["summary"]
    assert "李航" not in result["summary"] and "是否增加场次" in result["summary"]
    anchors = [a for r in result["summary_source_refs"] for a in r["anchor_texts"]]
    assert "整理预算" in anchors and not any("沈佳" in a for a in anchors)


@pytest.mark.parametrize("scope,method", [("summary", "extract_summary"), ("items", "extract")])
def test_failed_scope_preserves_saved_content(client, monkeypatch, scope, method):
    mid = create(client, "李航负责整理预算。")["id"]
    first = data(gen(client, mid))
    saved = data(client.patch(f"/api/v1/minutes/{first['id']}", json={"revision_no": first["revision_no"],
        "items":[{"id":first["action_items"][0]["id"],"confirm":True}]}))
    def fail(*args):
        raise AppError(503, 50301, "模拟服务不可用")
    monkeypatch.setattr(llm_client, method, fail)
    err(regenerate(client, mid, scope), 503, 50301)
    current = data(client.get(f"{BASE}/{mid}/minutes"))
    for field in ("status", "revision_no", "needs_regenerate", "summary_needs_regenerate", "summary", "summary_source_refs",
                  "conclusions", "action_items", "pending_items"):
        assert saved[field] == current[field]


@pytest.mark.parametrize("has_quote", [True, False], ids=["有开场引文", "缺引文"])
def test_metadata_only_discussion_uses_current_topics_and_evidence(client, config, monkeypatch, has_quote):
    title = "设施复核会"
    opening = "2027年4月8日15:30召开设施复核会"
    topics = ["显示设备通过验收", "搬迁楼层改为五楼"]
    raw = f"主持：先等同事接入。{opening}。\n林青：{topics[0]}。\n沈方：{topics[1]}。"
    mid = create(client, raw, title=title, meeting_datetime="2027-04-08T15:30")["id"]
    discussion = {"discussion": [{"content": opening, "evidence": [{"quote": opening}] if has_quote else []}]}
    items = [dict(content=t, item_type="conclusion", evidence=[{"quote": t}], owner=None,
                  owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned") for t in topics]
    responses = [{"items": items, "summary": discussion}, discussion, discussion]
    use_fake(monkeypatch, config, [reply(json.dumps(r, ensure_ascii=False)) for r in responses])
    first = data(gen(client, mid))

    def check(minutes, expected):
        overview, = (line for line in minutes["summary"].splitlines() if line.startswith("本次会议主要讨论："))
        assert opening not in overview and all(t in overview for t in expected)
        for topic in expected:
            assert any(topic in r["quote"] and any(t in overview for t in r["anchor_texts"])
                       for r in minutes["summary_source_refs"])

    check(first, topics)
    for index in (1, 0):
        current = data(client.get(f"{BASE}/{mid}/minutes"))
        data(client.patch(f"/api/v1/minutes/{first['id']}", json={"revision_no": current["revision_no"],
                          "delete_item_ids": [first["conclusions"][index]["id"]]}))
        saved = data(regenerate(client, mid, "summary"))
        check(saved, topics[:index])
        assert topics[index] not in saved["summary"]
    assert "本次会议主要讨论：暂无可概括的实质议题。" in saved["summary"]
