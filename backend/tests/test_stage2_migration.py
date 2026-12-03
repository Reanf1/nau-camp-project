"""真实执行双库迁移。MySQL 使用 pytest 临时数据目录，禁用网络及系统配置。"""
from hashlib import sha256
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time

from fastapi.testclient import TestClient
import pymysql
import pytest
from sqlalchemy import inspect, select

from app.core.config import Settings
from app.db.session import Database, PHASE2, SCHEMA, VERSION
from app.main import create_app
from app.models import Base, Meeting, SchemaMigration
from test_stage2_projects import PROJECTS, manual, seed
from conftest import BASE, data


def verify_schema(db):
    db.migrate()
    db.migrate()
    schema = inspect(db.engine)
    assert set(schema.get_table_names()) == set(Base.metadata.tables)
    for table in Base.metadata.sorted_tables:
        assert set(table.columns.keys()) == {c["name"] for c in schema.get_columns(table.name)}
    with db.read() as session:
        assert {r.version:r.checksum for r in session.scalars(select(SchemaMigration))} == {
            VERSION:sha256(SCHEMA.read_bytes()).hexdigest(), PHASE2.stem:sha256(PHASE2.read_bytes()).hexdigest()}


@pytest.mark.parametrize("legacy", [False, True])
def test_sqlite_migrate_idempotently(tmp_path, legacy):
    path = tmp_path/"phase2.db"
    if legacy:
        with sqlite3.connect(path) as con:
            con.executescript(SCHEMA.read_text())
            con.execute("ALTER TABLE meeting DROP COLUMN allocation_revision")
            con.execute("ALTER TABLE meeting_segment DROP COLUMN uncertain")
            con.execute("INSERT INTO schema_migration(version,checksum) VALUES (?,?)", (VERSION,sha256(SCHEMA.read_bytes()).hexdigest()))
            con.execute("INSERT INTO meeting(id,title,meeting_date,meeting_hour) VALUES (15,'旧会','2026-11-30','15:00')")
    db = Database("sqlite:///" + str(path))
    try:
        verify_schema(db)
        with db.read() as session:
            if legacy:
                assert session.get(Meeting,15).allocation_revision == 0
            assert not session.connection().exec_driver_sql("PRAGMA foreign_key_check").all()
    finally:
        db.engine.dispose()


def test_sqlite_detects_changed_phase2_migration(tmp_path):
    path = tmp_path/"local.db"
    db = Database("sqlite:///" + str(path))
    try:
        db.migrate()
        with sqlite3.connect(path) as con:
            con.execute("UPDATE schema_migration SET checksum='corrupt' WHERE version=?", (PHASE2.stem,))
        with pytest.raises(RuntimeError, match="阶段二迁移校验和"):
            db.migrate()
    finally:
        db.engine.dispose()


@pytest.mark.parametrize("prototype", [False, True])
def test_mysql8_migration_and_restrict_cleanup(tmp_path, prototype):
    server = shutil.which("mysqld")
    if not server or " 8.0." not in subprocess.check_output([server,"--no-defaults","--version"], text=True):
        pytest.skip("本机未安装 MySQL 8.0 服务端")
    directory = tmp_path/"mysql"
    directory.mkdir()
    command = [server,"--no-defaults","--datadir="+str(directory)]
    subprocess.run(command+["--initialize-insecure"], check=True, capture_output=True, timeout=90)
    # macOS 对 socket 文件名长度有严格上限；数据文件仍全部位于 tmp_path。
    with tempfile.TemporaryDirectory(prefix="nau-mysql-", dir="/tmp") as short:
        socket = str(Path(short)/"mysql.sock")
        proc = subprocess.Popen(command+["--skip-networking","--mysqlx=OFF","--socket="+socket,
            "--pid-file="+str(directory/"mysql.pid"),"--log-error="+str(directory/"error.log")],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic()+30
            while time.monotonic()<deadline:
                if proc.poll() is not None:
                    pytest.fail((directory/"error.log").read_text())
                try:
                    connection = pymysql.connect(unix_socket=socket, user="root")
                    break
                except pymysql.OperationalError:
                    time.sleep(.1)
            else:
                pytest.fail("隔离 MySQL 启动超时")
            with connection, connection.cursor() as cursor:
                cursor.execute("CREATE DATABASE t2 CHARACTER SET utf8mb4")
                cursor.execute("USE t2")
                for statement in SCHEMA.read_text().split(";"):
                    if statement.strip():
                        cursor.execute(statement)
                cursor.execute("ALTER TABLE meeting DROP COLUMN allocation_revision")
                cursor.execute("ALTER TABLE meeting_segment DROP COLUMN uncertain")
                cursor.execute("INSERT INTO schema_migration(version,checksum) VALUES (%s,%s)",
                               (VERSION,sha256(SCHEMA.read_bytes()).hexdigest()))
                if prototype:
                    early_projects(cursor.execute)
                connection.commit()
            cfg = Settings(_env_file=None, database_url=f"mysql+pymysql://root@localhost/t2?unix_socket={socket}",
                           storage_dir=tmp_path/"storage", llm_mode="mock", asr_mode="mock")
            with TestClient(create_app(cfg)) as client:
                if prototype:
                    client.app.state.db.migrate()
                    verify_early_projects(client)
                else:
                    verify_schema(client.app.state.db)
                pid, mid, _ = seed(client)
                manual(client,pid,"task",{"title":"人工任务"})
                data(client.delete(f"{BASE}/{mid}"))
                assert [e["title"] for e in data(client.get(f"{PROJECTS}/{pid}/tasks"))] == ["人工任务"]
                assert not data(client.get(f"{PROJECTS}/{pid}/facts"))
        finally:
            proc.terminate()
            proc.wait(timeout=30)


def early_projects(execute):
    """单项目原型的已生效历史、有效条目和已隐藏条目。"""
    statements = [
        """CREATE TABLE project(id INTEGER PRIMARY KEY /*!80000 AUTO_INCREMENT */,name VARCHAR(255) NOT NULL,
            description TEXT, task_set_revision INTEGER NOT NULL DEFAULT 0, deleted BOOL NOT NULL DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,updated_at DATETIME DEFAULT CURRENT_TIMESTAMP)""",
        "ALTER TABLE meeting ADD COLUMN project_id INTEGER",
        """CREATE TABLE project_task(id INTEGER PRIMARY KEY,project_id INTEGER NOT NULL,task_code VARCHAR(32) NOT NULL,
            origin_minutes_item_id INTEGER,title VARCHAR(255) NOT NULL,status VARCHAR(16) NOT NULL,revision_no INTEGER NOT NULL,
            FOREIGN KEY(project_id) REFERENCES project(id), FOREIGN KEY(origin_minutes_item_id) REFERENCES minutes_item(id))""",
        """CREATE TABLE task_review(id INTEGER PRIMARY KEY,project_id INTEGER NOT NULL,meeting_id INTEGER NOT NULL,
            minutes_id INTEGER NOT NULL,minutes_revision INTEGER NOT NULL,base_task_set_revision INTEGER NOT NULL,
            expected_task_set_revision INTEGER NOT NULL,status VARCHAR(24) NOT NULL)""",
        """CREATE TABLE task_change(id INTEGER PRIMARY KEY,review_id INTEGER,target_task_id INTEGER,source_minutes_item_id INTEGER,
            change_type VARCHAR(32),change_reason TEXT,status VARCHAR(16),source_refs JSON,before_snapshot JSON,after_snapshot JSON,
            resolved_at DATETIME,FOREIGN KEY(review_id) REFERENCES task_review(id),FOREIGN KEY(target_task_id) REFERENCES project_task(id))""",
        "INSERT INTO project(id,name,description,task_set_revision) VALUES (40,'旧项目','旧说明',6)",
        "INSERT INTO meeting(id,title,meeting_date,meeting_hour,project_id) VALUES (41,'旧会','2026-11-30','10:00',40)",
        """INSERT INTO meeting_document(id,meeting_id,version,active_meeting_id,raw_text,normalized_text,content_hash,
            char_count,estimated_tokens) VALUES(50,41,1,41,'提交名单','提交名单','h',4,3)""",
        "INSERT INTO minutes(id,meeting_id,document_id,status,summary,summary_source_refs,revision_no) VALUES(51,41,50,'saved','旧摘要','[]',2)",
        """INSERT INTO minutes_item(id,minutes_id,item_type,ordinal,content,owner_status,due_date_status,status,source_refs,
            evidence_status,is_manually_edited,deleted_at) VALUES
            (61,51,'action_item',1,'提交名单','unmentioned','unmentioned','done','[]','verified',0,NULL),
            (62,51,'action_item',2,'旧事项','unmentioned','unmentioned','open','[]','verified',0,'2026-12-01 00:00:00')""",
        "INSERT INTO project_task VALUES(71,40,'T-004',61,'提交名单','done',2),(72,40,'T-005',62,'旧事项','todo',1)",
        "INSERT INTO task_review VALUES(81,40,41,51,2,5,6,'resolved')",
        """INSERT INTO task_change VALUES(91,81,71,61,'complete','旧会已确认','applied',
            '[{"document_id":50,"segment_index":0,"char_start":0,"char_end":4,"quote":"提交名单","match_level":"exact"}]',
            '{"status":"todo"}','{"status":"done"}','2026-12-01 01:00:00')"""
    ]
    for statement in statements:
        execute(statement)


def verify_early_projects(client):
    from app.models.projects import MeetingItemAllocation
    from sqlalchemy import select

    p = data(client.get(PROJECTS+"/40"))
    assert p["state_revision"] == 6 and p["meetings"][0]["relation_source"] == "confirmed"
    tasks = data(client.get(PROJECTS+"/40/tasks"))
    assert [(t["id"],t["task_code"],t["status"]) for t in tasks] == [(71,"T-004","done"),(72,"T-005","todo")]
    review = data(client.get(PROJECTS+"/40/meetings/41/reviews/latest"))
    assert (review["id"],review["base_state_revision"],review["expected_state_revision"]) == (81,5,6)
    history, = data(client.get(PROJECTS+"/40/history"))
    assert (history["id"],history["target_task_id"],history["after_snapshot"]) == (91,71,{"status":"done"})
    assert history["source_refs"][0]["meeting_id"] == 41
    with client.app.state.db.read() as session:
        allocation = dict(session.execute(select(MeetingItemAllocation.minutes_item_id,MeetingItemAllocation.status)).all())
        assert allocation == {61:"confirmed",62:"superseded"}
    assert manual(client,40,"task",{"title":"新任务"})["task_code"] == "T-006"


def test_sqlite_early_task_review_upgrade(tmp_path):
    path = tmp_path/"prototype.db"
    with sqlite3.connect(path) as con:
        con.executescript(SCHEMA.read_text())
        con.execute("INSERT INTO schema_migration(version,checksum) VALUES (?,?)",(VERSION,sha256(SCHEMA.read_bytes()).hexdigest()))
        early_projects(con.execute)
    settings = Settings(_env_file=None,database_url="sqlite:///"+str(path),storage_dir=tmp_path/"storage")
    with TestClient(create_app(settings)) as client:
        client.app.state.db.migrate()
        verify_early_projects(client)
