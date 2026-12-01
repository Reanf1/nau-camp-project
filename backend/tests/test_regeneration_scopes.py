"""按范围生成必须只改选中的内容，摘要与卡片可以引用不同的原文版本。"""
import json
from datetime import date

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.models import MinutesItem
from app.schemas.llm import Candidate, Extraction, Quote
from app.services import llm_client
from app.services.grounder import Grounder
from app.services.transcript import prepare
from app.services.verifier import verify
from conftest import BASE, create, data, err, gen
from test_provider import reply, use_fake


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
    mid = create(client, raw)["id"]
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
    assert current["summary_needs_regenerate"] and current["summary"].startswith("会议主题：预算核查\n")
    changed = data(client.post(base + "/documents", json={"raw_text": "议题已经调整。\n" + raw, "confirm_overwrite": True}))
    before = stored_rows(client, saved)
    allocation = data(client.get(base))["allocation_revision"]

    summary = data(regenerate(client, mid, "summary"))
    assert (summary["revision_no"], summary["document_id"]) == (saved["revision_no"] + 1, first["document_id"])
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


def test_summary_provider_receives_current_cards_and_discards_stale_assignments(client, config, monkeypatch):
    raw = "李航负责整理预算。\n预算上限需要讨论。"
    mid = create(client, raw)["id"]
    first = data(gen(client, mid))
    saved = data(client.patch(f"/api/v1/minutes/{first['id']}", json={"revision_no": first["revision_no"],
        "items": [{"id": first["action_items"][0]["id"], "owner": "沈佳"}, {"item_type":"question", "content":"是否增加场次"}]}))
    obsolete = {"content": "李航负责整理预算", "evidence": [{"segment_index": 0, "quote":"李航负责整理预算。"}]}
    discussion = {"content": "讨论预算上限", "evidence": [{"segment_index": 1, "quote":"预算上限需要讨论。"}]}
    calls = use_fake(monkeypatch, config, [reply(json.dumps({"discussion":[discussion],"actions":[obsolete]}))])
    before = stored_rows(client, saved)
    result = data(regenerate(client, mid, "summary", guidance="突出预算限制"))
    assert len(calls) == 1
    payload = json.loads(calls[0]["messages"][1]["content"])
    assert payload["user_guidance"] == "突出预算限制" and [s["text"] for s in payload["segments"]] == raw.splitlines()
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


@pytest.mark.parametrize("source,reported,task,expected,day", [
    ("许棠：我来。\n季衡：好，你在 12 月 18 日之前把耳机巡检表交给我。", "许棠", "提交耳机巡检表", "许棠", "2026-12-18"),
    ("许棠：我来。\n季衡：你抽空看一下耳机巡检表。茶歇今天先不定。", "许棠", "检查耳机巡检表", "许棠", None),
    ("许棠：我来。\n吴芳：库存已核完。\n季衡：你抽空看一下耳机巡检表。", "许棠", "检查耳机巡检表", "许棠", None),
    ("章颖：我可以排一下值日班次。\n主持：可以，你负责排一下值日班次。", "章颖", "编制轮岗计划", "章颖", None),
    ("王悦：我可以先帮你检查一遍页面。\n赵宁：好，我发你。", "王悦", "检查页面", "王悦", None),
    ("陈晨：我和赵宁共同修改海报，不要再让沈佳参与。", "陈晨、赵宁、沈佳", "修改海报", "陈晨、赵宁", None),
    ("主持：周凯负责登记，通知周明和沈佳到场。", "周凯、周明、沈佳", "登记", "周凯", None),
    ("主持：周凯、郑琳整理清单，完成后交给周明。", "周凯、郑琳、周明", "整理清单", "周凯、郑琳", None),
    ("主持：不是小周负责。", "小周", "整理清单", None, None),
    ("主持：参照原排班，今天先不定。", "小周", "安排排班", None, None),
])
def test_owner_checks_use_grounded_names_and_turns(source, reported, task, expected, day):
    text, _, segments = prepare(source, 1000)
    last = segments[-1]
    candidate = Candidate(item_type="action_item", content=task, owner=reported, owner_status="explicit",
        due_date_raw="12月18日之前" if day else None, due_date_status="explicit" if day else "unmentioned",
        evidence=[Quote(quote=last.text, segment_index=last.segment_index)])
    _, _, (saved,) = verify(Extraction(items=[candidate], summary={}), Grounder(1, text, segments), date(2026, 12, 1))
    assert (saved["owner"], saved["due_time_display"]) == (expected, day)
    assert (saved["confirmation_source"] == "ai_confirmed") == (expected == reported)
    if len(segments) == 2:
        assert [r["segment_index"] for r in saved["source_refs"]] == [0, 1]


def test_joint_owners_survive_an_unrelated_deferred_item_in_the_same_turn():
    assignment = "应急手册和告警阈值就由郑磊和孙敏一起负责，下周一中午十二点前提交最终版到知识库。"
    source = "刘洋：同意，" + assignment + "至于采购归档服务，今天不作决定。另外移动端先预研，负责人目前待定。"
    text, _, segments = prepare(source, 1000)
    task = Candidate(item_type="action_item", content="郑磊和孙敏共同负责应急手册和告警阈值更新",
                     owner="郑磊、孙敏", owner_status="explicit", due_date_status="explicit",
                     due_date_raw="下周一中午十二点前", evidence=[Quote(quote=assignment)])
    _, _, (saved,) = verify(Extraction(items=[task], summary={}), Grounder(1, text, segments), date(2026, 12, 1))
    assert (saved["owner"], saved["confirmation_source"], saved["due_time_display"]) == (
        "郑磊、孙敏", "ai_confirmed", "2026-12-07 12:00")
