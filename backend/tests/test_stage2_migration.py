"""真实执行双库迁移。MySQL 使用 pytest 临时数据目录，禁用网络及系统配置。"""
from hashlib import sha256
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
from threading import Barrier

from fastapi.testclient import TestClient
import pymysql
import pytest
from sqlalchemy import inspect, select, text

from app.core.config import Settings
from app.db.ledger_migration import LEDGER
from app.db.session import Database, PHASE2, SCHEMA, VERSION
from app.main import create_app
from app.models import Base, Meeting, Project, SchemaMigration
from app.services import project_ledger
from conftest import API, BASE, PROJECTS, apply, choice, create, data, err, project, round_of, uid


def seed(client):
    pid = project(client)
    mid, minutes = round_of(client)
    apply(client, mid, choice(minutes["action_items"][0]["id"], pid, "create_task"),
          choice(minutes["conclusions"][0]["id"], pid, "create_conclusion"))
    return pid, mid, minutes


def verify_mysql_project_writes(client):
    # 项目名尚不存在时，两条连接也只能有一条通过校验并提交。
    start = Barrier(2)
    def create_named(name):
        start.wait(timeout=5)
        return client.post(PROJECTS, json={"name": name})

    with ThreadPoolExecutor(2) as pool:
        ok, conflict = sorted(pool.map(create_named, ["Straße", " STRASSE "]), key=lambda r: r.status_code)
    pid = data(ok)["id"]
    err(conflict, 409, 40905)
    mid = create(client, "首次核对。", project_id=pid)["id"]
    later = create(client, "再次核对。")["id"]
    db = client.app.state.db
    with ThreadPoolExecutor(1) as pool:
        with db.write() as session:
            session.get(Meeting, mid, with_for_update=True)
            deletion = pool.submit(client.delete, f"{PROJECTS}/{pid}")
            # 确认删除事务已在等待会议锁，再让持锁者关联另一场会议，以覆盖重查窗口。
            waiting = text("""SELECT COUNT(*) FROM performance_schema.data_lock_waits w
                JOIN performance_schema.data_locks l ON w.REQUESTING_ENGINE_LOCK_ID = l.ENGINE_LOCK_ID
                WHERE l.OBJECT_SCHEMA = DATABASE() AND l.OBJECT_NAME = 'meeting'""")
            deadline = time.monotonic() + 5
            while not session.scalar(waiting):
                assert time.monotonic() < deadline, "删除事务未等待会议锁"
                time.sleep(.01)
            meeting = session.get(Meeting, later, with_for_update=True)
            p = session.scalar(select(Project).filter_by(id=pid).with_for_update(nowait=True))
            project_ledger.link(session, p, meeting, "manual")
        assert data(deletion.result(timeout=5))["deleted"]
    with db.read() as session:
        assert [session.get(Meeting, key).allocation_revision for key in (mid, later)] == [1, 1]


def verify_schema(db):
    db.migrate()
    db.migrate()
    schema = inspect(db.engine)
    assert set(schema.get_table_names()) == set(Base.metadata.tables)
    for table in Base.metadata.sorted_tables:
        assert set(table.columns.keys()) == {c["name"] for c in schema.get_columns(table.name)}
    with db.read() as session:
        assert {r.version:r.checksum for r in session.scalars(select(SchemaMigration))} == {
            **{p.stem: sha256(p.read_bytes()).hexdigest() for p in LEDGER.parent.glob("00[3456]_*.sql")}, VERSION:sha256(SCHEMA.read_bytes()).hexdigest(), PHASE2.stem:sha256(PHASE2.read_bytes()).hexdigest()}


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
                if prototype:
                    for statement in SCHEMA.read_text().split(";"):
                        if statement.strip():
                            cursor.execute(statement)
                    cursor.execute("ALTER TABLE meeting DROP COLUMN allocation_revision")
                    cursor.execute("ALTER TABLE meeting_segment DROP COLUMN uncertain")
                    cursor.execute("INSERT INTO schema_migration(version,checksum) VALUES (%s,%s)",
                                   (VERSION,sha256(SCHEMA.read_bytes()).hexdigest()))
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
                    verify_mysql_project_writes(client)
                # 在 MySQL 上验证 006 的自增、中文 JSON、外键和研判幂等记录。
                topic=data(client.post(API+"/topics",json={"title":"能源评估"}))
                url=f"{API}/topics/{topic['id']}"
                for i in range(3):
                    data(client.post(url+"/materials",json={"title":str(i),"text":f"有效功率为{i+1}千瓦。"}))
                body={"request_id":uid(),"question_text":"有效功率是否一致？"}
                answer=data(client.post(url+"/decisions",json=body))
                assert answer["result_json"]["conflicts"] and data(client.post(url+"/decisions",json=body))==answer
                pid, mid, _ = seed(client)
                # 在真实 MySQL 上执行后台分段生成，覆盖排队租约、JSON 结果与 UTC 时间。
                task = data(client.post(f"{BASE}/{mid}/minutes:generate", params={"background":True},
                                        json={"mode":"regenerate","scope":"summary","confirm_overwrite":True}))
                deadline = time.monotonic() + 5
                while True:
                    done = data(client.get(f"/api/v1/background-tasks/{task['id']}"))
                    if done["status"] not in ("queued","running") or time.monotonic() >= deadline:
                        break
                    time.sleep(.02)
                assert done["status"] == "succeeded" and done["result"]["meeting_id"] == mid, done
                assert done["finished_at"].endswith("+00:00")
                clock = data(client.patch(f"{BASE}/{mid}",json={"meeting_datetime":"2026-12-01T23:34"}))
                assert clock["meeting_hour"]=="23:34" and clock["updated_at"].endswith("+00:00")
                assert data(client.get(f"{BASE}/{mid}/project-progress"))["current_meeting_changes"]["task_changes"]
                data(client.post(f"{PROJECTS}/{pid}/tasks", json={"title":"人工任务"}))
                data(client.delete(f"{BASE}/{mid}"))
                assert [e["title"] for e in data(client.get(f"{PROJECTS}/{pid}/tasks"))] == ["人工任务"]
                assert not data(client.get(f"{PROJECTS}/{pid}/conclusions"))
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
    history, = [event for event in data(client.get(PROJECTS+"/40/history")) if event["action"] == "update_task"]
    assert (history["target_id"], history["after_snapshot"]["status"]) == (71, "done")
    assert history["source_refs"][0]["meeting_id"] == 41
    with client.app.state.db.read() as session:
        allocation = dict(session.execute(select(MeetingItemAllocation.minutes_item_id,MeetingItemAllocation.status)).all())
        assert allocation == {61:"confirmed",62:"superseded"}
    assert data(client.post(PROJECTS+"/40/tasks", json={"title":"新任务"}))["task_code"] == "T-006"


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


def test_existing_phase2_history_and_manual_edits_upgrade(client,config,tmp_path):
    """复制真实旧审批数据到仅含 001/002 的独立库，再升级并核对源会议与人工字段。"""
    from app.models.projects import FactChange, ProjectFact, ProjectReview, ProjectTask, TaskChange

    pid, mid, minutes = seed(client)
    with client.app.state.db.write() as session:
        review = ProjectReview(project_id=pid, meeting_id=mid, minutes_id=minutes["id"], minutes_revision=1,
                               allocation_revision=1, base_state_revision=0, expected_state_revision=1, status="resolved")
        session.add(review)
        session.flush()
        task = session.scalar(select(ProjectTask)).id
        fact = session.scalar(select(ProjectFact))
        for model, item, fields in (
            (TaskChange, minutes["action_items"][0], {"target_task_id": task, "after_snapshot": {"status": "todo"}}),
            (FactChange, minutes["conclusions"][0], {"target_fact_id": fact.id, "after_snapshot": {"current_value": fact.current_value}}),
        ):
            session.add(model(project_id=pid, review_id=review.id, source_minutes_item_id=item["id"],
                              source_refs=item["source_refs"], change_type="create", change_reason="会议确认", status="applied", **fields))
        session.flush()
        row = session.get(ProjectTask, task)
        row.status, row.progress_note = "done", "人工复核"
        session.add(TaskChange(project_id=pid, target_task_id=task, change_type="update", change_reason="人工复核", status="applied",
                               before_snapshot={"status":"todo"}, after_snapshot={"status":"done","progress_note":"人工复核"}))
    target = tmp_path/"old-phase2.db"
    source = client.app.state.db.engine.url.database
    with sqlite3.connect(target) as con:
        con.executescript(SCHEMA.read_text())
        con.executescript(PHASE2.read_text())
        con.execute("ATTACH DATABASE ? AS seed",(source,))
        tables = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
        for (table,) in tables:
            fields = ",".join(row[1] for row in con.execute(f"PRAGMA table_info({table})"))
            predicate = " WHERE version IN ('001_phase1_base','002_phase2_projects')" if table=="schema_migration" else ""
            con.execute(f"INSERT INTO main.{table} ({fields}) SELECT {fields} FROM seed.{table}"+predicate)
    cfg = config.model_copy(update={"database_url":"sqlite:///"+str(target)})
    with TestClient(create_app(cfg)) as upgraded:
        verify_schema(upgraded.app.state.db)
        live, = data(upgraded.get(f"{PROJECTS}/{pid}/tasks"))
        assert (live["id"],live["status"],live["progress_note"])==(task,"done","人工复核")
        rows = data(upgraded.get(f"{BASE}/{mid}/project-progress"))["current_meeting_changes"]
        assert rows["task_changes"][0]["after_snapshot"]["status"]=="todo"
        assert rows["conclusion_changes"][0]["source_refs"][0]["meeting_id"]==mid
        assert data(upgraded.patch(f"{BASE}/{mid}",json={"meeting_datetime":"2026-12-01T23:34"}))["meeting_hour"]=="23:34"
        assert data(upgraded.get(f"/api/v1/tasks/{task}/history"))[0]["source_kind"]=="manual"
        manual_mid = data(upgraded.post(BASE, json={"title":"历史关联", "meeting_datetime":"2026-12-02T10:00", "input_mode":"audio"}))["id"]
        data(upgraded.post(f"{PROJECTS}/{pid}/meetings", json={"meeting_id":manual_mid}))
        data(upgraded.delete(f"{PROJECTS}/{pid}/meetings/{manual_mid}"))
        data(upgraded.delete(f"{BASE}/{mid}"))
        assert data(upgraded.get(f"{PROJECTS}/{pid}"))["meetings"]==[]
        live, = data(upgraded.get(f"{PROJECTS}/{pid}/tasks"))
        assert live["progress_note"]=="人工复核" and not data(upgraded.get(f"{PROJECTS}/{pid}/conclusions"))

        # 已应用 003 的库也会纠正删除事件。二次启动不会改写手工解除关联的历史。
        with sqlite3.connect(target) as con:
            con.execute("DELETE FROM schema_migration WHERE version='004_system_meeting_deletion'")
            con.execute("UPDATE project_event SET source_kind='manual' WHERE action='delete_meeting'")
        upgraded.app.state.db.migrate()
        # 还原到已有业务数据的 004 库，验证 005 单独升级并可重复启动。
        with sqlite3.connect(target) as con:
            con.execute("DELETE FROM schema_migration WHERE version='005_background_tasks_and_guards'")
            for table in ("background_task","minutes_date_warning","kept_stale_contribution","meeting_suggestion_lease"):
                con.execute(f"DROP TABLE {table}")
        verify_schema(upgraded.app.state.db)
        assert data(upgraded.get("/api/v1/background-tasks")) == {"active_count":0,"tasks":[]}
        events = data(upgraded.get(f"{PROJECTS}/{pid}/history"))
        assert {e["action"]: e["source_kind"] for e in events if e["action"] in ("delete_meeting", "remove_meeting")} == {
            "delete_meeting": "system", "remove_meeting": "manual"}
