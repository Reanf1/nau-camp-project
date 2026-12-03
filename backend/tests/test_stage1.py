"""阶段一验收：从公开 API 检查输入、版本、编辑与实际 Office 文件内容。"""
import sqlite3
from urllib.parse import unquote
from io import BytesIO

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Cm
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import func, select

from app.core.config import Settings
from app.db.session import Database, PRE_REFINEMENT_CHECKSUM, SCHEMA, VERSION
from app.main import create_app
from app.models import Base, LLMCallLog, Meeting, MinutesItem, SchemaMigration
from app.services.export_service import ACTION_HEADERS
from conftest import BASE, METADATA, create, data, err, gen


def test_system_and_config(client):
    assert data(client.get("/health")) == {"status":"ok", "database":"ok"}
    now = client.get("/api/v1/time", headers={"X-Trace-Id": "diagnosis-1"})
    assert now.json()["trace_id"] == "diagnosis-1"
    assert set(data(now)) == {"iso","date","time","timestamp","timezone"}
    caps = data(client.get("/api/v1/system/capabilities"))
    assert all(caps[k]["available"] and caps[k]["mode"] == "mock" for k in ["llm","asr","tts"])
    assert caps["limits"]["t1_max_chars"] == 100000
    s = Settings(_env_file=None, llm_provider="openai", dashscope_api_key="fake", tts_api_key="own")
    assert [x.get_secret_value() for x in (s.llm_api_key,s.asr_api_key,s.tts_api_key)] == ["","fake","own"]
    err(client.get("/missing"), 404, 40401)


def test_p1_01_required_metadata_and_upload(client):
    r = client.post(BASE, data=METADATA, files={"file": ("meeting.txt", "王悦：王悦：同步进展。\r\n陈晨：  今天顺利。".encode("utf-8-sig"))})
    m = data(r)
    assert m["title"] == METADATA["title"] and m["participants"] == []
    assert (m["meeting_date"], m["meeting_hour"]) == ("2026-11-30", "15:00")
    mid = m["id"]
    doc = data(client.get(f"{BASE}/{mid}/document"))
    assert doc["normalized_text"] == "王悦：同步进展。\n陈晨： 今天顺利。"
    assert data(client.get(BASE, params={"q":"筹备"}))[0]["id"] == mid
    assert data(client.get(BASE, params={"q":"%"})) == []
    err(client.post(f"{BASE}/{mid}/documents", files={"file":("a.pdf",b"x")}), 415, 41500)
    err(client.post(f"{BASE}/{mid}/documents", files={"file":("a.txt",b"\xff")}), 422, 42200)
    saved = data(gen(client, mid))
    assert data(client.get(f"{BASE}/{mid}"))["participants"] == ["王悦", "陈晨"]
    assert saved["summary"] and saved["summary_source_refs"] and saved["status"] == "saved"
    assert saved["revision_no"] == 1 and data(gen(client, mid)) == saved


def test_p1_02_task_owners_dates_do_not_bleed(client):
    m = create(client, "主持：王悦负责整理材料，陈晨负责明天提交预算。\nAlice: Bob will prepare slides by next Friday.",
               meeting_date="2026-11-30")
    out = data(gen(client, m["id"]))
    tasks = out["action_items"]
    assert len(tasks) == 3, out
    assert [(a["owner"],a["due_date"]) for a in tasks] == [("王悦",None),("陈晨","2026-12-01"),("Bob","2026-12-11")]
    assert "陈晨" not in tasks[0]["source_refs"][0]["quote"]


@pytest.mark.parametrize("multipart", [False, True], ids=["json", "txt"])
@pytest.mark.parametrize("field,value", [
    ("title", None), ("title", " \u3000 "), ("meeting_date", None), ("meeting_date", "2026-02-30"),
    ("meeting_date", "2026-1-01"), ("meeting_date", "2026-12-01T00:00:00"), ("meeting_date", 1704067200),
    ("meeting_hour", None), ("meeting_hour", "9:00"), ("meeting_hour", "23:01"), ("meeting_hour", "24:00")])
def test_invalid_meeting_fields(client, multipart, field, value):
    fields = dict(METADATA)
    if value is None:
        del fields[field]
    else:
        fields[field] = value
    if multipart:
        response = client.post(BASE, data=fields, files={"file": ("a.txt", "原文".encode())})
    else:
        response = client.post(BASE, json={**fields, "raw_text": "原文"})
    err(response, 422, 42200)
    assert [e["field"] for e in response.json()["data"]] == [f"body.{field}"]
    assert data(client.get(BASE)) == []


def test_metadata_edit_audit_and_participant_extraction(client):
    raw = "第一场会议：活动筹备。\n会议形式：线上。\n地点：会议室。\n背景：校内活动。\n李航：我负责联系场地。\n陈晨：同意。\n李航：收到。"
    mid = create(client, raw)["id"]
    url = f"{BASE}/{mid}"
    data(client.post(url+"/documents", json={"raw_text":raw}))
    assert data(client.get(url))["participants"] == []
    saved = data(gen(client, mid))
    assert "本次会议主要讨论：" in saved["summary"] and "行动待办（共 1 项，另有 0 项待确认）：" in saved["summary"]
    before = data(client.get(url))
    assert before["participants"] == ["李航", "陈晨"]
    audit_count = len(data(client.get(url + "/audit-logs")))
    after = data(client.patch(url, json={"title":"  校内活动  ", "meeting_date":"2027-01-01",
                                         "meeting_hour":"00:00", "participants":["王悦", "王悦"]}))
    assert (after["title"], after["participants"]) == ("校内活动", ["王悦"])
    log = data(client.get(url+"/audit-logs"))[0]
    assert (log["biz_type"], log["biz_id"], log["action"]) == ("meeting", mid, "update_meeting")
    assert (log["before_json"], log["after_json"]) == (before, after)
    assert len(data(client.get(url + "/audit-logs"))) == audit_count + 1
    refreshed = data(client.get(url + "/minutes"))
    assert refreshed["summary"].split("\n", 2) == [
        "会议主题：校内活动", "会议时间：2027-01-01 00:00", saved["summary"].split("\n", 2)[2]]
    assert refreshed["summary_source_refs"] == saved["summary_source_refs"]
    assert refreshed["revision_no"] == saved["revision_no"]
    # 原本打开的草稿仍可按旧版本号保存。
    custom = "人工摘要\n会议时间：另行通知"
    data(client.patch(f"/api/v1/minutes/{saved['id']}", json={"revision_no": saved["revision_no"], "summary": custom}))
    data(client.patch(url, json={"title": "新标题"}))
    assert data(client.get(url + "/minutes"))["summary"] == custom
    for patch in ({"title":" "}, {"meeting_date":None}, {"meeting_hour":"4:00"}, {"participants":None}):
        err(client.patch(url, json=patch), 422, 42200)
    out = data(gen(client, mid, mode="regenerate", confirm_overwrite=True))
    assert "会议时间：2027-01-01 00:00" in out["summary"]
    assert data(client.get(url))["participants"] == ["王悦"]
    data(client.delete(url))
    err(client.patch(url, json={"meeting_hour":"23:00"}), 404, 40401)


@pytest.mark.parametrize("summary,patch", [
    ("会议主题：人工标题\n讨论记录", {"meeting_hour": "09:00"}),
    ("会议主题：人工标题\n会议时间：手写时间\n讨论记录", {"title": METADATA["title"], "participants": ["王悦"]}),
])
def test_meeting_edit_preserves_summary_without_matching_headers_or_actual_change(client, summary, patch):
    mid = create(client, "下周议程待定。")["id"]
    saved = data(gen(client, mid))
    edited = data(client.patch(f"/api/v1/minutes/{saved['id']}", json={
        "revision_no": saved["revision_no"], "summary": summary}))
    data(client.patch(f"{BASE}/{mid}", json=patch))
    assert data(client.get(f"{BASE}/{mid}/minutes")) == edited


def test_spoken_assignments_and_decisions(client):
    raw = ("陈晨：赵宁，你明天下午五点前确认一下。\n陈晨：王悦先出海报初稿，周四晚上八点前。"
           "\n陈晨：李航这边负责整理预算，周五中午十二点前。\n李航：我可以联系场地。\n陈晨：可以，你负责联系。"
           "\n陈晨：报名表联系方式只收一种，不要收太多。\n陈晨：先按八十人准备，优先申请报告厅。")
    meeting = create(client, raw, meeting_date="2026-12-01")
    out = data(gen(client, meeting["id"]))
    tasks = out["action_items"]
    assert [(i["owner"], i["due_time_display"]) for i in tasks] == [
        ("赵宁","2026-12-02 17:00"), ("王悦","2026-12-03 20:00"), ("李航","2026-12-04 12:00"), ("李航",None)]
    assert [ref["segment_index"] for ref in tasks[-1]["source_refs"]] == [1,2]
    assert len(out["conclusions"]) == 2 and not out["pending_items"]
    assert all(i["confidence"] >= 90 and i["confirmation_source"] == "ai_confirmed"
               for i in tasks + out["conclusions"])
    assert all(label in out["summary"] for label in ("会议主题", "会议时间", "本次会议主要讨论", "核心结论（共 2 项）", "行动待办（共 4 项"))


def test_edit_deadline_clear_and_empty_field_location(client):
    meeting = create(client, "李航负责明天联系场地。")
    minutes = data(gen(client, meeting["id"]))
    url = f"/api/v1/minutes/{minutes['id']}"
    item = minutes["action_items"][0]
    for revision, (value, day, state) in enumerate([
            ("2026-12-03 20:00", "2026-12-03", "explicit"), ("尽快", None, "tbd"),
            ("", None, "unmentioned"), ("周五", "2026-12-04", "explicit"), (None, None, "unmentioned")], 1):
        patch = {"id":item["id"], "due_time_display":value, "owner":""}
        edited, = data(client.patch(url, json={"revision_no":revision, "items":[patch]}))["action_items"]
        assert (edited["due_time_display"], edited["due_date"], edited["due_date_raw"], edited["due_date_status"]) == (
            value or None, day, value or None, state)
        assert edited["owner"] is None and edited["owner_status"] == "unmentioned"
        assert edited["confirmation_source"] == "manual_confirmed"
    for patch, location in [
        ({"summary":" "}, {"target":"summary","item_id":None,"item_type":None}),
        ({"items":[{"id":item["id"],"content":None}]},
         {"target":"item","item_id":item["id"],"item_type":"action_item","item_index":0}),
        ({"items":[{"item_type":"question","content":"新的议题"},{"item_type":"conclusion","content":""}]},
         {"target":"item","item_id":None,"item_type":"conclusion","item_index":1}),
    ]:
        response = client.patch(url, json={"revision_no":6, **patch})
        err(response, 422, 42210)
        assert response.json()["data"] == location
        assert data(client.get(f"{BASE}/{meeting['id']}/minutes"))["revision_no"] == 6


def test_p1_03_tentative(client):
    m = create(client, "王悦提议抽奖，陈晨说今天不定。\n会议决定采用蓝色方案。")
    out = data(gen(client, m["id"]))
    assert len(out["pending_items"]) == 1 and "抽奖" in out["pending_items"][0]["content"]
    assert len(out["conclusions"]) == 1 and "蓝色" in out["conclusions"][0]["content"]
    assert all(i["owner"] is None for i in out["pending_items"] + out["conclusions"])
    assert not out["action_items"]


def test_p1_04_missing_owner(client):
    m = create(client, "王悦：需要整理发票。\n请准备预算，负责人待定。", participants=["王悦","陈晨"])
    tasks = data(gen(client, m["id"]))["action_items"]
    assert [(i["owner_status"],i["owner"]) for i in tasks] == [("unmentioned",None),("tbd",None)]


@pytest.mark.parametrize("when,raw,expected,state", [
    ("2026-12-06","明天","2026-12-07","explicit"), ("2026-12-31","后天","2027-01-02","explicit"),
    ("2026-12-07","本周三前","2026-12-09","explicit"),("2026-12-06","下周五","2026-12-11","explicit"),
    ("2026-12-01","周四晚上八点前","2026-12-03","explicit"),("2026-12-01","2027-01-04","2027-01-04","explicit"),
    ("2026-11-30","尽快",None,"tbd"),("2026-11-30","下周再看",None,"tbd"),("2026-11-30","",None,"unmentioned")])
def test_p1_05_dates(client, when, raw, expected, state):
    m = create(client, f"张三负责提交报告，{raw}。", meeting_date=when)
    task, = data(gen(client,m["id"]))["action_items"]
    assert (task["due_date_raw"],task["due_date"],task["due_date_status"]) == (raw or None,expected,state)


def test_p1_06_empty_no_action_and_limits(client, config):
    for raw in ("", " \u3000\t\r\n"):
        err(client.post(BASE,json={**METADATA,"raw_text":raw}),422,42210)
    config.t1_max_chars = 10
    err(client.post(BASE,json={**METADATA,"raw_text":"😀"*11}),413,41300)
    with client.app.state.db.read() as session:
        assert session.scalar(select(func.count()).select_from(Meeting)) == 0
        assert session.scalar(select(func.count()).select_from(LLMCallLog)) == 0
    m = create(client,"今天晴。没有待办。")
    assert not data(gen(client,m["id"]))["action_items"]


def test_discussion_without_assignment_and_deadline_without_owner(client):
    m = create(client,"大家讨论了如何准备预算。\n本周三前提交报告。")
    task, = data(gen(client,m["id"]))["action_items"]
    assert task["owner_status"] == "unmentioned" and task["owner"] is None
    assert task["due_date_raw"] == "本周三前" and task["due_time_display"] == "2026-12-02"


def test_p1_07_versioned_unicode_grounding_and_history(client):
    m = create(client, "张一：😀𠮷同步。\n李二：提交𠮷😀报告。\n李二：明天再核对。")
    base = f"{BASE}/{m['id']}"
    old = data(client.get(base+"/document"))
    out = data(gen(client,m["id"]))
    ref = out["action_items"][0]["source_refs"][0]
    assert old["normalized_text"][ref["char_start"]:ref["char_end"]] == ref["quote"]
    assert ref["document_id"] == old["id"] and ref["segment_index"] == 1
    for s in old["segments"]:
        assert old["normalized_text"][s["char_start"]:s["char_end"]] == s["text"]
    err(client.post(base+"/documents",json={"raw_text":"新稿"}),409,40908)
    new = data(client.post(base+"/documents", files={"file":("new.txt","王悦：新稿。".encode())},
                           data={"confirm_overwrite":"true"}))
    assert new["version"] == 2 and new["is_active"]
    assert data(gen(client,m["id"]))["needs_regenerate"]
    assert not data(client.get(base+f"/documents/{old['id']}"))["is_active"]
    another = create(client, "另外一个会议。")
    err(client.get(f"{BASE}/{another['id']}/documents/{old['id']}"),404,40401)
    assert data(client.delete(base))["deleted"]
    for suffix in ("","/document","/minutes","/audit-logs"):
        err(client.get(base+suffix),404,40401)
    assert data(client.get(base+f"/documents/{old['id']}"))["is_deleted"]


def test_p1_08_09_edit_exports_restart(client, config):
    m = create(client,"王悦负责明天提交报告。准备物料，负责人待定。",title="活动讨论")
    mid = m["id"]
    out = data(gen(client,mid))
    rid = out["id"]
    url = f"/api/v1/minutes/{rid}"
    first, second = out["action_items"]
    patch = {"revision_no":1,"summary":"人工核对摘要","items":[{"id":first["id"],"owner":None,"due_date":None,"due_date_raw":None},
             {"item_type":"question","content":"人工议题"}],"delete_item_ids":[second["id"]]}
    saved = data(client.patch(url,json=patch))
    assert saved["revision_no"] == 2 and saved["pending_items"][0]["evidence_status"] == "manual"
    a, = saved["action_items"]
    assert a["owner"] is a["due_date"] is a["due_date_raw"] is None
    err(client.patch(url,json=patch),409,40901)
    err(client.patch(url,json={"revision_no":2,"items":[{"id":a["id"],"content":" "}]}),422,42210)
    ref = dict(a["source_refs"][0],char_end=999)
    err(client.patch(url,json={"revision_no":2,"items":[{"id":a["id"],"source_refs":[ref]}]}),422,42212)
    assert data(client.get(f"{BASE}/{mid}"))["allocation_revision"] == 1
    audit = data(client.get(f"{BASE}/{mid}/audit-logs"))[0]
    assert audit["action"] == "edit" and audit["before_json"]["revision_no"] == 1 and audit["after_json"]["revision_no"] == 2
    with client.app.state.db.read() as session:
        assert session.get(MinutesItem,second["id"]).deleted_at
    with TestClient(create_app(config)) as again:
        assert data(again.get(f"{BASE}/{mid}/minutes")) == saved
        downloads = {f:again.get(url+"/export",params={"format":f}) for f in ["md","docx","xlsx"]}
    assert all(r.status_code == 200 and "attachment" in r.headers["content-disposition"] for r in downloads.values())
    md = downloads["md"].content.decode()
    assert "| 序号 | 任务内容 |" in md and "人工核对摘要" in md and "未提及" in md
    # 未修改的摘要出处仍可包含同一句。软删只移除行动项表中的该条记录。
    assert second["content"] not in md.split("## 三、行动项清单")[1].split("## 四、")[0]
    word = Document(BytesIO(downloads["docx"].content))
    assert [p.text for p in word.paragraphs if p.style.name in ("Title", "Heading 1")] == [
        "活动讨论", "一、会议摘要", "二、已确定结论", "三、行动项清单", "四、待确认事项"]
    assert "人工核对摘要" in [p.text for p in word.paragraphs]
    book = load_workbook(BytesIO(downloads["xlsx"].content))
    assert book.sheetnames == ["摘要","已确定结论","行动项","待确认事项"]
    rows = list(book["行动项"].values)
    assert rows[0] == ACTION_HEADERS and len(rows) == 2
    assert rows[1][2:4] == ("未提及","未提及") and rows[1][7] == "第 1 段"
    assert rows[1][8] == a["source_refs"][0]["quote"]
    assert book["待确认事项"]["C2"].value == "人工议题"


def test_database_baseline(client):
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    tables = {x[0] for x in con.execute("select name from sqlite_master where type='table'")}
    assert tables == {"schema_migration", "meeting", "meeting_document", "meeting_segment", "minutes",
                      "minutes_item", "audit_log", "llm_call_log", "idempotency_record"}
    for table in (Base.metadata.tables[name] for name in tables):
        assert {r[1] for r in con.execute(f"PRAGMA table_info({table.name})")} == set(table.c.keys())
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("INSERT INTO meeting(id,title,meeting_date,meeting_hour) VALUES (1,'会议','2026-11-30','00:00')")
    insert = """INSERT INTO meeting_document(meeting_id, version, active_meeting_id, raw_text,
        normalized_text, content_hash, char_count, estimated_tokens) VALUES (1, ?, ?, 'A', 'A', 'hash', 1, 1)"""
    con.execute(insert, (1, 1))
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(insert, (2, 1))
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(insert, (1, None))
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("DELETE FROM meeting WHERE id=1")
    con.close()
    db = client.app.state.db
    db.migrate()
    with db.read() as session:
        assert session.scalar(select(func.count()).select_from(SchemaMigration).where(SchemaMigration.version == VERSION)) == 1
        assert session.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert session.connection().exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"


def test_upgrade_registered_legacy_database(tmp_path):
    # 用旧版可空日期和旧条目字段建立临时库，保留一条跨表引用和三种来源的历史条目。
    path = tmp_path/"old.db"
    with sqlite3.connect(path) as con:
        con.executescript(SCHEMA.read_text(encoding="utf-8"))
        con.execute("DROP TABLE meeting")
        con.execute("""CREATE TABLE meeting(id INTEGER PRIMARY KEY, title VARCHAR(255) NOT NULL,
            meeting_date DATE, participants JSON NOT NULL, allocation_revision INTEGER DEFAULT 0,
            model_name VARCHAR(128), deleted BOOL DEFAULT 0, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP)""")
        con.execute("ALTER TABLE minutes DROP COLUMN summary_needs_regenerate")
        for field in ("due_time_display","confidence","confirmation_source"):
            con.execute(f"ALTER TABLE minutes_item DROP COLUMN {field}")
        con.execute("INSERT INTO schema_migration(version,checksum) VALUES (?,?)", (VERSION,PRE_REFINEMENT_CHECKSUM))
        con.execute("""INSERT INTO meeting(id,title,participants,created_at)
            VALUES (9,'旧会议','[]','2026-11-30 22:00:00')""")
        con.execute("""INSERT INTO meeting_document(id,meeting_id,version,active_meeting_id,raw_text,
            normalized_text,content_hash,char_count,estimated_tokens) VALUES (7,9,1,9,'原文','原文','hash',2,2)""")
        con.execute("""INSERT INTO minutes(id,meeting_id,document_id,status,summary,summary_source_refs)
            VALUES (8,9,7,'saved','原摘要','[]')""")
        for ordinal, (kind, evidence, manual) in enumerate([
                ("question","needs_review",0), ("conclusion","verified",0), ("action_item","manual",1)], 1):
            con.execute("""INSERT INTO minutes_item(minutes_id,item_type,ordinal,content,owner_status,
                due_date_raw,due_date_status,status,source_refs,evidence_status,is_manually_edited)
                VALUES (8,?,?,'原条目','unmentioned','尽快','tbd','open','[]',?,?)""", (kind,ordinal,evidence,manual))
    db = Database("sqlite:///"+path.as_posix())
    try:
        db.migrate()
        db.migrate()
        with db.read() as session:
            m = session.get(Meeting,9)
            assert str(m.meeting_date) == "2026-12-01" and m.meeting_hour == "00:00"
            items = session.scalars(select(MinutesItem).order_by(MinutesItem.id)).all()
            assert [(i.confirmation_source,i.confidence,i.due_time_display) for i in items] == [
                ("unconfirmed",75,"尽快"), ("ai_confirmed",100,"尽快"), ("manual_confirmed",100,"尽快")]
            assert not session.connection().exec_driver_sql("PRAGMA foreign_key_check").all()
            assert session.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    finally:
        db.engine.dispose()


def test_all_export_formats_include_saved_time_confidence_and_confirmation(client):
    raw = "陈晨：赵宁，你明天下午五点前确认一下。\n王悦：我提议加茶歇，今天不定。"
    mid = create(client, raw, meeting_date="2026-12-01", meeting_hour="09:00")["id"]
    minutes = data(gen(client, mid))
    url = f"/api/v1/minutes/{minutes['id']}"
    saved = data(client.patch(url, json={"revision_no":1, "items":[{"item_type":"action_item",
                      "content":"联系场地", "owner":"李航", "due_time_display":"2026-12-04"}]}))
    task, manual = saved["action_items"]
    expected_headers = ("序号","任务内容","负责人","截止时间","状态","置信度","确认方式","来源段号","原文依据摘录")
    expected_values = [task["content"], "赵宁", "2026-12-02 17:00", "未完成", "94%", "AI确认"]
    manual_values = [manual["content"], "李航", "2026-12-04", "未完成", "100%", "人工确认"]
    def download(fmt):
        response = client.get(url+"/export", params={"format":fmt}, headers={"Origin":"http://localhost:8080"})
        assert response.status_code == 200
        fallback, name = response.headers["content-disposition"].split("; filename*=UTF-8''")
        assert fallback == f'attachment; filename="minutes-{minutes["id"]}.{fmt}"'
        assert unquote(name) == f"2026-12-01_活动筹备会.{fmt}"
        assert "Content-Disposition" in response.headers["access-control-expose-headers"]
        return response.content

    md = download("md").decode()
    assert md.startswith("# 活动筹备会\n") and "- 会议时间：2026-12-01 09:00" in md
    assert "| 序号 | 任务内容 | 负责人 | 截止时间 | 状态 | 确认与出处 |" in md
    assert " | ".join(expected_values[:4]) in md and " | ".join(manual_values[:4]) in md
    assert "AI确认 · 置信度 94% · 第 1 段" in md and "人工确认 · 置信度 100%" in md
    assert "## 四、待确认事项" in md and "【待确认议题】" in md and "置信度 72%" in md and "> 原文依据：「" in md
    assert md.count("会议时间：") == 1 and all(t not in md for t in ("<br>", "原文 #", "纪要版本"))

    word = Document(BytesIO(download("docx")))
    meta, actions = word.tables
    cells = lambda row: [c.text for c in row.cells]
    assert ["会议时间","2026-12-01 09:00"] in [cells(r) for r in meta.rows]
    assert cells(actions.rows[0]) == ["序号", "任务内容", "负责人", "截止时间", "状态与出处"]
    for row, values in zip(actions.rows[1:], [expected_values, manual_values]):
        assert cells(row)[1:4] == values[:3]
        assert all(value in cells(row)[4] for value in values[3:])
    assert "第 1 段" in cells(actions.rows[1])[4]
    assert not actions.autofit
    assert actions.rows[0]._tr.trPr.find(qn("w:tblHeader")) is not None
    shade = actions.cell(0, 0)._tc.tcPr.find(qn("w:shd"))
    assert (shade.get(qn("w:val")), shade.get(qn("w:fill"))) == ("clear", "E2F0EA")
    for col, width in zip(actions.columns, [1.1, 7.4, 2.1, 3.1, 3.7]):
        assert col.width.cm == pytest.approx(width, abs=.01)
        assert all(c.width == col.width for c in col.cells)
    section = word.sections[0]
    assert [getattr(section, k).cm for k in ("page_width","page_height","left_margin","right_margin","top_margin","bottom_margin")] == pytest.approx([21,29.7,1.8,1.8,2,2], abs=.01)
    fonts = word.styles["Normal"].element.rPr.rFonts
    assert [fonts.get(qn("w:" + name)) for name in ("ascii","hAnsi","eastAsia")] == ["微软雅黑"] * 3
    assert str(word.styles["Title"].font.color.rgb) == "073E32"
    assert any(p.text.startswith("原文依据：「") and p.paragraph_format.left_indent > Cm(0) for p in word.paragraphs)
    assert any("待确认 · 置信度 72% · 出处：第 2 段" in p.text for p in word.paragraphs)

    book = load_workbook(BytesIO(download("xlsx")))
    summary = dict(list(book["摘要"].values)[1:])
    assert summary["会议时间"] == "2026-12-01 09:00"
    assert {"本次会议主要讨论", "核心结论", "行动待办", "其他重要信息", "参考出处", "原文依据摘录"} <= summary.keys()
    assert "纪要版本" not in summary and "摘要" not in summary
    assert list(book["已确定结论"].values)[0] == ("序号","结论内容","置信度","确认方式","来源段号","原文依据摘录")
    pending = list(book["待确认事项"].values)
    assert pending[0] == ("序号","类型","事项内容","负责人","截止时间","状态","置信度","来源段号","原文依据摘录")
    assert pending[1][1] == "待确认议题" and pending[1][3:8] == (None, None, None, "72%", "第 2 段")
    header, first, second = book["行动项"].values
    assert header == expected_headers
    assert list(first[1:7]) == expected_values and list(second[1:7]) == manual_values
    assert first[7:] == ("第 1 段", task["source_refs"][0]["quote"])
    for sheet in book:
        assert sheet.freeze_panes == "A2" and sheet.auto_filter.ref == sheet.dimensions
        assert sheet["A1"].font.bold and sheet["A1"].fill.fgColor.rgb.endswith("E2F0EA")
        assert all(c.alignment.wrap_text and c.border.left.style == "thin" for row in sheet for c in row)
    assert book["行动项"].column_dimensions["B"].width >= 46 and book["行动项"].column_dimensions["I"].width >= 54
    assert book["行动项"]["B3"].fill.fgColor.rgb != book["行动项"]["B2"].fill.fgColor.rgb


def test_xlsx_preserves_long_literal_text(client):
    mid = create(client,"同步进展。")["id"]
    minutes = data(gen(client,mid))
    url = f"/api/v1/minutes/{minutes['id']}"
    content = "=1+1" + "😀𠮷" * 18000
    data(client.patch(url,json={"revision_no":1,"items":[{"item_type":"action_item","content":content}]}))
    sheet = load_workbook(BytesIO(client.get(url+"/export?format=xlsx").content))["行动项"]
    cells = [sheet.cell(i,2) for i in range(2,sheet.max_row+1)]
    assert "".join(c.value for c in cells) == content
    assert all(c.data_type == "s" and len(c.value.encode("utf-16-le")) <= 65534 for c in cells)
    assert len(cells) > 1 and all(24 <= sheet.row_dimensions[c.row].height <= 409 for c in cells)


def test_verifier_handles_first_person_with_date_and_qualified_tbd_owner():
    from datetime import date as _date
    from app.schemas.llm import Candidate, Claim, Extraction, Quote
    from app.services.transcript import prepare
    from app.services.verifier import Grounder, verify

    raw = (
        "李航：我本周三前负责把PPT终稿发给所有讲师确认；"
        "另外还需要有人核对一下投影仪和麦克风，但人选目前待定，周五前弄好就行。"
    )
    normalized, _, spans = prepare(raw, 10000)
    grounder = Grounder(1, normalized, spans)
    extraction = Extraction(
        summary=[Claim(content="李航本周三前把PPT终稿发给讲师确认。", evidence=[Quote(quote=spans[0].text, segment_index=0)])],
        items=[
            Candidate(
                item_type="action_item",
                content="本周三前把PPT终稿发给所有讲师确认。",
                evidence=[Quote(quote="我本周三前负责把PPT终稿发给所有讲师确认", segment_index=0)],
                owner="李航",
                owner_status="explicit",
                due_date_raw="本周三前",
                due_date_status="explicit",
            ),
            Candidate(
                item_type="action_item",
                content="核对投影仪和麦克风，人选目前待定，周五前弄好。",
                evidence=[Quote(quote="另外还需要有人核对一下投影仪和麦克风，但人选目前待定，周五前弄好就行。", segment_index=0)],
                owner=None,
                owner_status="tbd",
                due_date_raw="周五前",
                due_date_status="explicit",
            ),
        ],
    )
    _, _, items = verify(extraction, grounder, _date(2026, 11, 30))
    assert items[0]["evidence_status"] == "verified"
    assert items[0]["owner"] == "李航" and items[0]["owner_status"] == "explicit"
    assert items[0]["due_date"] == _date(2026, 12, 2)
    assert items[1]["evidence_status"] == "verified"
    assert items[1]["owner"] is None and items[1]["owner_status"] == "tbd"
    assert items[1]["due_date"] == _date(2026, 12, 4)


def test_verifier_handles_concise_question_and_qualified_due_clause():
    from app.schemas.llm import Candidate, Claim, Extraction, Quote
    from app.services.transcript import prepare
    from app.services.verifier import Grounder, verify

    raw = "李航：我负责核对物资清单，具体时间待定。王悦：我提议加个茶歇，陈晨说今天先不定。"
    normalized, _, spans = prepare(raw, 10000)
    grounder = Grounder(1, normalized, spans)
    extraction = Extraction(
        summary=[Claim(content="李航核对物资清单，茶歇提议暂不定。", evidence=[Quote(quote=spans[0].text, segment_index=0)])],
        items=[
            Candidate(
                item_type="action_item",
                content="核对物资清单",
                evidence=[Quote(quote="我负责核对物资清单，具体时间待定。", segment_index=0)],
                owner="李航",
                owner_status="explicit",
                due_date_raw="具体时间待定",
                due_date_status="tbd",
            ),
            Candidate(
                item_type="question",
                content="是否加茶歇",
                evidence=[Quote(quote="我提议加个茶歇，陈晨说今天先不定。", segment_index=1)],
                owner=None,
                owner_status="unmentioned",
                due_date_raw=None,
                due_date_status="unmentioned",
            ),
        ],
    )
    _, _, items = verify(extraction, grounder, None)
    assert items[0]["evidence_status"] == "verified" and items[0]["owner"] == "李航" and items[0]["due_date_status"] == "tbd"
    assert items[1]["evidence_status"] == "needs_review" and items[1]["item_type"] == "question"


def test_document_version_timestamps_are_utc(client):
    from datetime import datetime, timedelta

    mid = create(client, "第一次讨论。")["id"]
    url = f"{BASE}/{mid}"
    first = data(client.get(url+"/document"))
    second = data(client.post(url+"/documents", json={"raw_text":"第二次讨论。"}))
    for version in (first, second):
        assert datetime.fromisoformat(version["created_at"]).utcoffset() == timedelta(0)
        historical = data(client.get(f"{url}/documents/{version['id']}"))
        assert historical["created_at"] == version["created_at"]
    assert data(client.get(url+"/document"))["created_at"] == second["created_at"]
    data(client.delete(url))
    assert data(client.get(f"{url}/documents/{first['id']}"))["created_at"] == first["created_at"]


@pytest.mark.parametrize("confirmation", [{"confirm": True}, {"confirmation_source": "manual_confirmed"}])
def test_one_click_confirms_ai_item_and_audits_snapshots(client, confirmation):
    mid = create(client, "赵宁负责确认场地。")["id"]
    before = data(gen(client, mid))
    item, = before["action_items"]
    assert item["confirmation_source"] == "ai_confirmed" and item["review_hint"]
    url = f"/api/v1/minutes/{before['id']}"
    response = client.patch(url, json={"revision_no":before["revision_no"], "items":[{"id":item["id"], **confirmation}]})
    after = data(response)
    confirmed, = after["action_items"]
    assert (confirmed["id"], confirmed["confirmation_source"], confirmed["confidence"], confirmed["review_hint"]) == (
        item["id"], "manual_confirmed", 100, None)
    assert after["revision_no"] == before["revision_no"] + 1
    assert data(client.get(f"{BASE}/{mid}/minutes")) == after
    log, = data(client.get(f"{BASE}/{mid}/audit-logs"))
    assert (log["action"], log["biz_type"], log["biz_id"], log["trace_id"]) == (
        "edit", "minutes", before["id"], response.json()["trace_id"])
    assert (log["before_json"], log["after_json"]) == (before, after)


@pytest.mark.parametrize("title,expected", [
    ('AI /实践\\分享:筹备*?"<>|\x01\x80  讨论.', "AI 实践 分享 筹备 讨论"),
    ('/*?.."', "会议纪要"),
    ("𠮷" * 100, "𠮷" * 55),
])
def test_download_filename_handles_unsafe_and_multibyte_titles(client, title, expected):
    meeting = create(client, "陈晨：讨论安排。", title=title, meeting_date="2026-12-01")
    minutes = data(gen(client, meeting["id"]))
    response = client.get(f"/api/v1/minutes/{minutes['id']}/export?format=md")
    assert response.status_code == 200
    header = response.headers["content-disposition"]
    assert header.isascii() and header.startswith(f'attachment; filename="minutes-{minutes["id"]}.md"; ')
    name = unquote(header.split("filename*=UTF-8''")[1])
    assert name == f"2026-12-01_{expected}.md" and len(name.encode()) <= 255


def test_exports_keep_missing_states_multiline_and_human_references(client):
    from app.models import Minutes

    raw = "陈晨：确认参会名单。\n王悦：核对海报。"
    mid = create(client, raw)["id"]
    minutes = data(gen(client, mid))
    url = f"/api/v1/minutes/{minutes['id']}"
    doc = data(client.get(f"{BASE}/{mid}/document"))
    refs = [{k: seg[k] for k in ("segment_index", "char_start", "char_end")} |
            {"document_id": doc["id"], "quote": seg["text"], "match_level":"manual"} for seg in doc["segments"]]
    summary = "会议主题：旧标题\n会议时间：旧时间\n本次会议主要讨论：第一行\n第二行\n其他重要信息：核实材料"
    patch = {"revision_no":minutes["revision_no"], "summary":summary, "summary_source_refs":refs[::-1],
             "items":[{"item_type":"action_item", "content":"核对 A | B\n整理材料", "owner_status":"tbd",
                       "due_date_status":"tbd", "status":"done", "source_refs":refs},
                      {"item_type":"action_item", "content":"另行整理材料"}]}
    saved = data(client.patch(url, json=patch))
    ids = {item["content"]:item["id"] for item in saved["action_items"]}
    with client.app.state.db.write() as session:
        # 已保存的待确认行动项也须完整展示其三态、完成状态和出处。
        pending = session.get(MinutesItem, ids["另行整理材料"])
        pending.confirmation_source = "unconfirmed"
        pending.confidence = 75
        session.get(Minutes, minutes["id"]).model_name = "已保存模型"
    def download(fmt):
        res = client.get(url + "/export", params={"format":fmt})
        assert res.status_code == 200
        return res.content

    md = download("md").decode()
    assert r"| 核对 A \| B 整理材料 | 待确认 | 待确认 | 已完成 |" in md
    assert "参考出处：第 1、2 段" in md and "【待确认行动项】另行整理材料" in md
    assert "负责人：未提及 · 截止时间：未提及 · 状态：未完成" in md
    assert "旧标题" not in md and "旧时间" not in md and "<br>" not in md
    word = Document(BytesIO(download("docx")))
    assert any("已保存模型" == c.text for r in word.tables[0].rows for c in r.cells)
    visible = [p.text for p in word.paragraphs]
    assert "参考出处：第 1、2 段" in visible and any("第一行\n第二行" in p for p in visible)
    assert any("【待确认行动项】另行整理材料" in p for p in visible)
    last = [c.text for c in word.tables[1].rows[-1].cells]
    assert last[2:4] == ["待确认","待确认"] and last[4].startswith("已完成\n") and last[4].endswith("第 1、2 段")
    book = load_workbook(BytesIO(download("xlsx")))
    overview = {r[0].value:r[1] for r in book["摘要"]}
    assert overview["本次会议主要讨论"].value == "第一行\n第二行"
    assert overview["参考出处"].value == "第 1、2 段"
    sheet = book["摘要"]
    assert sheet.row_dimensions[overview["本次会议主要讨论"].row].height > sheet.row_dimensions[overview["会议时间"].row].height
    assert list(book["行动项"].values)[-1][2:5] == ("待确认","待确认","已完成")
    assert list(book["待确认事项"].values)[-1][1:7] == ("待确认行动项","另行整理材料","未提及","未提及","未完成","75%")
