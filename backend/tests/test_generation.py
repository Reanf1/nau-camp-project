"""TC-P1-10/11：真实并发事务、晚到丢弃、失败补偿和三道质量检查。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import pytest

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import Minutes, MinutesItem
from app.schemas.llm import Candidate, Claim, Extraction, Quote
from app.services import llm_client
from app.services.transcript import prepare
from app.services.verifier import Grounder, verify
from conftest import BASE, create, data, err, gen


def test_p1_10_failed_first_and_saved_regeneration(client, monkeypatch):
    mid = create(client, "王悦负责整理材料。")["id"]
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


@pytest.mark.parametrize("field",["generation_attempt_id","target_document_id","source_content_hash","base_revision_no","lease_expires_at"])
def test_p1_11_each_lock_field_is_checked(client, monkeypatch, field):
    mid = create(client, "第一次会议。")["id"]
    base = f"{BASE}/{mid}"
    first_doc = data(client.get(base+"/document"))["id"]
    data(client.post(base+"/documents",json={"raw_text":"准备报告。"}))
    normal = llm_client.extract
    def changed(db,config,rid,spans,metadata,guidance):
        result = normal(db,config,rid,spans,metadata,guidance)
        with db.write() as session:
            row = session.get(Minutes,rid)
            replacement = {"generation_attempt_id":"later","target_document_id":first_doc,"source_content_hash":"0"*64,
                           "base_revision_no":17,"lease_expires_at":utcnow()-timedelta(seconds=1)}
            setattr(row,field,replacement[field])
        return result
    monkeypatch.setattr(llm_client,"extract",changed)
    err(gen(client,mid),409,40901)
    out = data(client.get(base+"/minutes"))
    assert out["document_id"] is None and out["revision_no"] == 0 and not out["action_items"]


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


def test_quoted_fragment_cannot_reverse_negation_or_swap_task_roles():
    text, _, spans = prepare("会议不同意采用方案。\n王悦负责整理材料，陈晨负责明天提交预算。", 100)
    grounder = Grounder(4, text, spans)
    negative = Quote(quote="采用方案", segment_index=0)
    both = Quote(quote=spans[1].text, segment_index=1)
    result = Extraction(summary=[Claim(content="采用方案", evidence=[negative])], items=[
        Candidate(item_type="conclusion", content="采用方案", evidence=[negative], owner=None,
                  owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned"),
        Candidate(item_type="action_item", content="整理材料", evidence=[both], owner="陈晨",
                  owner_status="explicit", due_date_raw="明天", due_date_status="explicit")])
    summary, _, items = verify(result, grounder, None)
    assert "不同意" in summary and all(i["evidence_status"] == "needs_review" for i in items)
    assert items[1]["owner"] is None and items[1]["due_date_raw"] is None


def test_partial_edit_clears_fields_independently(client):
    mid = create(client,"王悦负责明天整理报告。",meeting_date="2026-11-30")["id"]
    generated = data(gen(client,mid))
    url = f"/api/v1/minutes/{generated['id']}"
    item = generated["action_items"][0]
    cleared = data(client.patch(url,json={"revision_no":1,"items":[{"id":item["id"],"due_date":None}]}))["action_items"][0]
    assert (cleared["due_date"],cleared["due_date_raw"],cleared["due_date_status"]) == (None,"明天","tbd")
    assert cleared["owner"] == item["owner"]
    cleared = data(client.patch(url,json={"revision_no":2,"items":[{"id":item["id"],"due_date_raw":None}]}))["action_items"][0]
    assert (cleared["due_date"],cleared["due_date_raw"],cleared["due_date_status"]) == (None,None,"unmentioned")


def test_ensure_takes_over_expired_confirmed_generation(client):
    mid = create(client,"王悦负责整理资料。")["id"]
    first = data(gen(client, mid))
    with client.app.state.db.write() as session:
        row = session.get(Minutes, first["id"])
        row.status = "generating"
        row.generation_attempt_id = "interrupted"
        row.target_document_id = row.document_id
        row.base_revision_no = row.revision_no
        row.lease_expires_at = utcnow()-timedelta(seconds=1)
    second = data(gen(client, mid))
    assert second["revision_no"] == 2 and second["status"] == "saved"
    assert len(second["action_items"]) == 1
    assert second["action_items"][0]["id"] != first["action_items"][0]["id"]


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


@pytest.mark.parametrize("claim,source", [
    ("报名表收两种联系方式", "报名表只收一种联系方式。"),
    ("按90人准备", "先按八十人准备。"),
    ("不同意采用蓝色方案", "同意采用蓝色方案。"),
    ("采用蓝色方案", "不同意采用蓝色方案。")])
def test_fabricated_numbers_and_negation_stay_unconfirmed(claim, source):
    text, _, spans = prepare(source, 100)
    ref = Quote(quote=source, segment_index=0)
    candidate = Candidate(item_type="conclusion", content=claim, confidence=99, evidence=[ref], owner=None,
                          owner_status="unmentioned", due_date_raw=None, due_date_status="unmentioned")
    _, _, items = verify(Extraction(summary=[Claim(content=source, evidence=[ref])],items=[candidate]),
                         Grounder(1,text,spans), None)
    assert items[0]["confidence"] <= 75 and items[0]["confirmation_source"] == "unconfirmed"


@pytest.mark.parametrize("reply,indices,confirmed", [
    ("陈晨：可以，你负责联系。", [0,1], True), ("陈晨：可以，你负责联系。", [0], True),
    ("陈晨：可以，你负责联系。", [1], True), ("陈晨：可以，你负责提交预算。", [0,1], False),
    ("李航：可以，你负责联系。", [0], False)])
def test_spoken_offer_recovers_missing_citation(reply, indices, confirmed):
    text, _, spans = prepare("李航：我可以联系场地。\n" + reply, 200)
    quotes = [Quote(quote=spans[i].text, segment_index=i) for i in indices]
    candidate = Candidate(item_type="action_item", content="联系场地", evidence=quotes, confidence=96,
                          owner="李航", owner_status="explicit", due_date_raw=None, due_date_status="unmentioned")
    _, _, items = verify(Extraction(summary=[Claim(content="联系场地", evidence=quotes)], items=[candidate]),
                         Grounder(1, text, spans), None)
    item, = items
    assert (item["confirmation_source"] == "ai_confirmed") is confirmed
    assert item["owner"] == ("李航" if confirmed else None)
    assert [r["segment_index"] for r in item["source_refs"]] == ([0,1] if confirmed else indices)
