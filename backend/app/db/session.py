"""阶段一基线迁移、会话与短事务。所有写入先锁同一会议行。"""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import BACKEND_DIR
from app.db import legacy_projects, ledger_migration

SCHEMA = BACKEND_DIR.parent / "db" / "schema.sql"
VERSION = "001_phase1_base"
PRE_REFINEMENT_CHECKSUM = "8b3599efc1361faf821f288c0821163d639be531d042ca9cddabf288dc524187"
PRE_SUMMARY_FLAG_CHECKSUM = "d1deb3e9aa880b6b2323359a985f0a259f1462890472074ddd3da6493cd33846"


def upgrade_stage1(conn, statements, mysql):
    """升级已登记的旧基线，保留会议、条目 ID 和所有外键引用。"""
    meeting_ddl = next(s for s in statements if s.startswith("CREATE TABLE IF NOT EXISTS meeting ("))
    if mysql:
        if "meeting_hour" not in {c["name"] for c in inspect(conn).get_columns("meeting")}:
            conn.exec_driver_sql("ALTER TABLE meeting ADD COLUMN meeting_hour VARCHAR(5)")
        conn.exec_driver_sql("""UPDATE meeting SET meeting_date = COALESCE(meeting_date,
            DATE(DATE_ADD(created_at, INTERVAL 8 HOUR))), meeting_hour = COALESCE(meeting_hour, '00:00')""")
        conn.exec_driver_sql("""ALTER TABLE meeting MODIFY title VARCHAR(255) NOT NULL,
            MODIFY meeting_date DATE NOT NULL, MODIFY meeting_hour VARCHAR(5) NOT NULL,
            MODIFY participants JSON NOT NULL DEFAULT ('[]')""")
        checks = {c["name"] for c in inspect(conn).get_check_constraints("meeting")}
        hours = ",".join(f"'{hour:02d}:00'" for hour in range(24))
        for name, rule in (("meeting_title_nonempty", "length(trim(title)) > 0"),
                           ("meeting_whole_hour", f"meeting_hour IN ({hours})")):
            if name not in checks:
                conn.exec_driver_sql(f"ALTER TABLE meeting ADD CONSTRAINT {name} CHECK ({rule})")
    else:
        # SQLite 修改列的 NOT NULL 需重建父表；在同一事务内复制后恢复原表名。
        conn.exec_driver_sql(meeting_ddl.replace("EXISTS meeting (", "EXISTS meeting_upgrade (", 1))
        columns = {c["name"] for c in inspect(conn).get_columns("meeting")}
        if "allocation_revision" not in columns:
            conn.exec_driver_sql("ALTER TABLE meeting ADD COLUMN allocation_revision INTEGER NOT NULL DEFAULT 0")
        legacy_column = ""
        if "project_id" in columns:
            conn.exec_driver_sql("ALTER TABLE meeting_upgrade ADD COLUMN project_id INTEGER REFERENCES project(id)")
            legacy_column = ",project_id"
        conn.exec_driver_sql(f"""INSERT INTO meeting_upgrade
            (id,title,meeting_date,meeting_hour,participants,allocation_revision,model_name,deleted,updated_at,created_at{legacy_column})
            SELECT id,title,COALESCE(meeting_date,DATE(created_at,'+8 hours')),'00:00',
            participants,allocation_revision,model_name,deleted,updated_at,created_at{legacy_column} FROM meeting""")
        conn.exec_driver_sql("DROP TABLE meeting")
        conn.exec_driver_sql("ALTER TABLE meeting_upgrade RENAME TO meeting")
    existing = {c["name"] for c in inspect(conn).get_columns("minutes_item")}
    for column, definition in (
        ("due_time_display", "VARCHAR(128)"),
        ("confidence", "INTEGER NOT NULL DEFAULT 100 CHECK (confidence BETWEEN 0 AND 100)"),
        ("confirmation_source", "VARCHAR(24) NOT NULL DEFAULT 'ai_confirmed' "
         "CHECK (confirmation_source IN ('ai_confirmed','manual_confirmed','unconfirmed'))"),
    ):
        if column not in existing:
            conn.exec_driver_sql(f"ALTER TABLE minutes_item ADD COLUMN {column} {definition}")
    conn.exec_driver_sql("""UPDATE minutes_item SET
        due_time_display = COALESCE(CAST(due_date AS CHAR), SUBSTR(due_date_raw,1,128)),
        confidence = CASE WHEN evidence_status = 'needs_review' THEN 75 ELSE 100 END,
        confirmation_source = CASE WHEN item_type = 'question' OR evidence_status = 'needs_review' THEN 'unconfirmed'
            WHEN is_manually_edited OR evidence_status = 'manual' THEN 'manual_confirmed' ELSE 'ai_confirmed' END,
        review_hint = CASE WHEN evidence_status = 'needs_review' THEN '建议优先检查' ELSE review_hint END""")


PHASE2 = SCHEMA.parent / "migrations" / "002_phase2_projects.sql"


def upgrade_stage2(conn):
    version = PHASE2.stem
    sql = PHASE2.read_text(encoding="utf-8")
    checksum = sha256(sql.encode()).hexdigest()
    old = conn.scalar(text("SELECT checksum FROM schema_migration WHERE version=:v"), {"v": version})
    if old == checksum:
        return
    if old is not None:
        raise RuntimeError("已应用的阶段二迁移校验和不一致")
    for table, column, definition in (("meeting", "allocation_revision", "INTEGER"),
                                      ("meeting_segment", "uncertain", "BOOL")):
        if column not in {c["name"] for c in inspect(conn).get_columns(table)}:
            conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {definition} NOT NULL DEFAULT 0")
    legacy = legacy_projects.prepare(conn)
    for statement in sql.split(";"):
        if statement.strip():
            conn.exec_driver_sql(statement)
    if legacy:
        ledger_migration.add_columns(conn)
        legacy_projects.transfer(conn)
    conn.execute(text("INSERT INTO schema_migration(version, checksum) VALUES (:v,:c)"), {"v":version, "c":checksum})


class Database:
    def __init__(self, database_url: str):
        url = make_url(database_url)
        options = {}
        if url.get_backend_name() == "sqlite":
            if url.database and url.database != ":memory:" and not Path(url.database).is_absolute():
                url = url.set(database=str(BACKEND_DIR / url.database))
            options["connect_args"] = {"check_same_thread": False, "timeout": 15}
            if url.database in (None, ":memory:"):
                options["poolclass"] = StaticPool
        elif url.get_backend_name() == "mysql":
            url = url.update_query_dict({"charset": "utf8mb4"})
            options["pool_pre_ping"] = True
            options["connect_args"] = {"init_command": "SET time_zone = '+00:00'"}
        self.engine = create_engine(url, hide_parameters=True, **options)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        if self.engine.dialect.name == "sqlite":
            event.listen(self.engine, "connect", self._configure_sqlite)

    @staticmethod
    def _configure_sqlite(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")

    @contextmanager
    def read(self):
        with self.sessions() as session:
            if self.engine.dialect.name == "sqlite":
                # sqlite3 默认不会为 SELECT 开事务；显式保证纪要头和条目属于同一快照。
                session.execute(text("BEGIN"))
            yield session

    @contextmanager
    def write(self):
        with self.sessions.begin() as session:
            if self.engine.dialect.name == "sqlite":
                session.execute(text("BEGIN IMMEDIATE"))
            elif self.engine.dialect.name == "mysql":
                # 等到会议与项目锁后重新读取最新的归属和幂等记录。
                session.connection(execution_options={"isolation_level": "READ COMMITTED"})
            yield session

    def migrate(self):
        sql = SCHEMA.read_text(encoding="utf-8")
        checksum = sha256(sql.encode()).hexdigest()
        with self.engine.connect() as conn:
            mysql = self.engine.dialect.name == "mysql"
            if mysql:
                if conn.scalar(text("SELECT GET_LOCK('nau_phase1_migration', 30)")) != 1:
                    raise RuntimeError("等待数据库迁移锁超时")
            else:
                conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                # 基线第一个语句创建迁移登记表。MySQL 的 DDL 自动提交，允许中断后重跑。
                statements = [s.strip() for s in sql.split(";") if s.strip()]
                conn.exec_driver_sql(statements[0])
                old = conn.scalar(text("SELECT checksum FROM schema_migration WHERE version=:v"), {"v": VERSION})
                if old and old != checksum:
                    if old == PRE_REFINEMENT_CHECKSUM:
                        upgrade_stage1(conn, statements, mysql)
                    elif old != PRE_SUMMARY_FLAG_CHECKSUM:
                        raise RuntimeError("已应用的阶段一迁移校验和不一致")
                    if "summary_needs_regenerate" not in {c["name"] for c in inspect(conn).get_columns("minutes")}:
                        conn.exec_driver_sql("ALTER TABLE minutes ADD COLUMN summary_needs_regenerate BOOL NOT NULL DEFAULT '0'")
                    if not mysql and conn.exec_driver_sql("PRAGMA foreign_key_check").first():
                        raise RuntimeError("升级后的外键引用不一致")
                    conn.execute(text("UPDATE schema_migration SET checksum=:c WHERE version=:v"),
                                 {"v": VERSION, "c": checksum})
                elif old is None:
                    for statement in statements[1:]:
                        conn.exec_driver_sql(statement)
                    conn.execute(text("INSERT INTO schema_migration(version, checksum) VALUES (:v, :c)"),
                                 {"v": VERSION, "c": checksum})
                upgrade_stage2(conn)
                ledger_migration.upgrade(conn)
                conn.commit()
            finally:
                if mysql:
                    conn.execute(text("SELECT RELEASE_LOCK('nau_phase1_migration')"))
                else:
                    conn.rollback()
                    conn.exec_driver_sql("PRAGMA foreign_keys=ON")
