"""阶段一基线迁移、会话与短事务。所有写入先锁同一会议行。"""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import BACKEND_DIR

SCHEMA = BACKEND_DIR.parent / "db" / "schema.sql"
VERSION = "001_phase1_base"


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
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                # 基线第一个语句创建迁移登记表。MySQL 的 DDL 自动提交，允许中断后重跑。
                statements = [s.strip() for s in sql.split(";") if s.strip()]
                conn.exec_driver_sql(statements[0])
                old = conn.scalar(text("SELECT checksum FROM schema_migration WHERE version=:v"), {"v": VERSION})
                if old:
                    if old != checksum:
                        raise RuntimeError("已应用的阶段一迁移校验和不一致")
                    return
                for statement in statements[1:]:
                    conn.exec_driver_sql(statement)
                conn.execute(text("INSERT INTO schema_migration(version, checksum) VALUES (:v, :c)"),
                             {"v": VERSION, "c": checksum})
                conn.commit()
            finally:
                if mysql:
                    conn.execute(text("SELECT RELEASE_LOCK('nau_phase1_migration')"))
