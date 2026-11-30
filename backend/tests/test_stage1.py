"""阶段一验收：从公开 API 检查输入、版本、编辑与实际 Office 文件内容。"""
import sqlite3
from io import BytesIO

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import func, select

from app.core.config import Settings
from app.db.session import SCHEMA
from app.main import create_app
from app.models import Base, LLMCallLog, Meeting, MinutesItem, SchemaMigration
from app.services.export_service import ACTION_HEADERS
from conftest import BASE, create, data, err, gen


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


def test_p1_01_optional_meeting_and_upload(client):
    r = client.post(BASE, files={"file": ("meeting.txt", "王悦：王悦：同步进展。\r\n陈晨：  今天顺利。".encode("utf-8-sig"))})
    m = data(r)
    assert m["title"] == "未命名会议" and m["participants"] == ["王悦","陈晨"]
    assert m["meeting_date"] is None
    mid = m["id"]
    doc = data(client.get(f"{BASE}/{mid}/document"))
    assert doc["normalized_text"] == "王悦：同步进展。\n陈晨： 今天顺利。"
    assert data(client.get(BASE, params={"q":"未命名"}))[0]["id"] == mid
    assert data(client.get(BASE, params={"q":"%"})) == []
    err(client.post(f"{BASE}/{mid}/documents", files={"file":("a.pdf",b"x")}), 415, 41500)
    err(client.post(f"{BASE}/{mid}/documents", files={"file":("a.txt",b"\xff")}), 422, 42200)
    saved = data(gen(client, mid))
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


def test_p1_03_tentative(client):
    m = create(client, "王悦提议抽奖，陈晨说今天不定。\n会议决定采用蓝色方案。")
    out = data(gen(client, m["id"]))
    assert len(out["questions"]) == 1 and "抽奖" in out["questions"][0]["content"]
    assert len(out["conclusions"]) == 1 and "蓝色" in out["conclusions"][0]["content"]
    assert all(i["owner"] is None for i in out["questions"] + out["conclusions"])
    assert not out["action_items"]


def test_p1_04_missing_owner(client):
    m = create(client, "王悦：需要整理发票。\n请准备预算，负责人待定。", participants=["王悦","陈晨"])
    tasks = data(gen(client, m["id"]))["action_items"]
    assert [(i["owner_status"],i["owner"]) for i in tasks] == [("unmentioned",None),("tbd",None)]


@pytest.mark.parametrize("when,raw,expected,state", [
    ("2026-12-06","明天","2026-12-07","explicit"), ("2026-12-31","后天","2027-01-02","explicit"),
    ("2026-12-07","本周三前","2026-12-09","explicit"),("2026-12-06","下周五","2026-12-11","explicit"),
    (None,"下周五",None,"tbd"),(None,"2027-01-04","2027-01-04","explicit"),
    ("2026-11-30","尽快",None,"tbd"),("2026-11-30","下周再看",None,"tbd"),(None,"",None,"unmentioned")])
def test_p1_05_dates(client, when, raw, expected, state):
    m = create(client, f"张三负责提交报告，{raw}。", meeting_date=when)
    task, = data(gen(client,m["id"]))["action_items"]
    assert (task["due_date_raw"],task["due_date"],task["due_date_status"]) == (raw or None,expected,state)


def test_p1_06_empty_no_action_and_limits(client, config):
    for raw in ("", " \u3000\t\r\n"):
        err(client.post(BASE,json={"raw_text":raw}),422,42210)
    config.t1_max_chars = 10
    err(client.post(BASE,json={"raw_text":"😀"*11}),413,41300)
    with client.app.state.db.read() as session:
        assert session.scalar(select(func.count()).select_from(Meeting)) == 0
        assert session.scalar(select(func.count()).select_from(LLMCallLog)) == 0
    m = create(client,"今天晴。没有待办。")
    assert not data(gen(client,m["id"]))["action_items"]


def test_discussion_without_assignment_and_deadline_without_owner(client):
    m = create(client,"大家讨论了如何准备预算。\n本周三前提交报告。")
    task, = data(gen(client,m["id"]))["action_items"]
    assert task["owner_status"] == "unmentioned" and task["owner"] is None
    assert task["due_date_raw"] == "本周三前" and task["due_date_status"] == "tbd"


def test_p1_07_versioned_unicode_grounding_and_history(client):
    m = create(client, "张一：😀𠮷同步。\n李二：提交𠮷😀报告。\n李二：提交𠮷😀报告。")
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
    assert saved["revision_no"] == 2 and saved["questions"][0]["evidence_status"] == "manual"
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
    assert second["content"] not in md.split("## 行动项")[1]
    word = Document(BytesIO(downloads["docx"].content))
    assert [p.text for p in word.paragraphs] == ["活动讨论","摘要","已确定结论","待确认议题","行动项"]
    assert any("人工核对摘要" == c.text for table in word.tables for row in table.rows for c in row.cells)
    book = load_workbook(BytesIO(downloads["xlsx"].content))
    assert book.sheetnames == ["摘要","已确定结论","待确认议题","行动项"]
    rows = list(book["行动项"].values)
    assert rows[0] == ACTION_HEADERS and len(rows) == 2
    assert rows[1][2:4] == ("未提及","未提及") and "原文 #" in rows[1][5]
    assert rows[1][6] == a["source_refs"][0]["quote"]
    assert book["待确认议题"]["B2"].value == "人工议题"


def test_database_baseline(client):
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    tables = {x[0] for x in con.execute("select name from sqlite_master where type='table'")}
    assert tables == set(Base.metadata.tables)
    for table in Base.metadata.sorted_tables:
        assert {r[1] for r in con.execute(f"PRAGMA table_info({table.name})")} == set(table.c.keys())
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("INSERT INTO meeting(id,title,participants) VALUES (1,'会议','[]')")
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
        assert session.scalar(select(func.count()).select_from(SchemaMigration)) == 1
        assert session.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert session.connection().exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"


def test_xlsx_preserves_long_literal_text(client):
    mid = create(client,"同步进展。")["id"]
    minutes = data(gen(client,mid))
    url = f"/api/v1/minutes/{minutes['id']}"
    content = "=1+1" + "😀𠮷" * 18000
    data(client.patch(url,json={"revision_no":1,"items":[{"item_type":"action_item","content":content}]}))
    sheet = load_workbook(BytesIO(client.get(url+"/export?format=xlsx").content))["行动项"]
    cells = [sheet.cell(i,2) for i in range(2,sheet.max_row+1)]
    assert "".join(c.value for c in cells) == content
    assert all(c.data_type == "s" for c in cells)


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
                evidence=[Quote(quote=spans[0].text, segment_index=0)],
                owner="李航",
                owner_status="explicit",
                due_date_raw="本周三前",
                due_date_status="explicit",
            ),
            Candidate(
                item_type="action_item",
                content="核对投影仪和麦克风，人选目前待定，周五前弄好。",
                evidence=[Quote(quote=spans[1].text, segment_index=1)],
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
    assert items[1]["evidence_status"] == "verified" and items[1]["item_type"] == "question"
