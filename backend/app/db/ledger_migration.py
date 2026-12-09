"""升级分钟约束、软删除字段，并把既有已审批变更迁成可重放的事件。"""

from hashlib import sha256
from pathlib import Path
import re

from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from app.models import Meeting, Minutes, MinutesItem
from app.models.projects import (
    FactChange,
    MeetingItemAllocation,
    MeetingProject,
    ProjectEvent,
    ProjectFact,
    ProjectReview,
    ProjectTask,
    TaskChange,
)

LEDGER = Path(__file__).resolve().parents[3] / "db/migrations/003_project_ledger.sql"


def add_columns(conn):
    for table, fields in {
        "project_task": {"deleted": "BOOL NOT NULL DEFAULT 0"},
        "project_fact": {"deleted": "BOOL NOT NULL DEFAULT 0"},
        "meeting_item_allocation": {
            "minutes_revision": "INTEGER",
            "suggestion": "JSON",
            "target_action": "VARCHAR(24)",
            "target_task_id": "INTEGER REFERENCES project_task(id)",
            "target_conclusion_id": "INTEGER REFERENCES project_fact(id)",
            "proposed_payload": "JSON",
        },
    }.items():
        names = {c["name"] for c in inspect(conn).get_columns(table)}
        for name, definition in fields.items():
            if name not in names:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    if conn.dialect.name == "mysql":
        # MySQL 忽略列级 REFERENCES。已补过列的中断迁移也要检查实际外键。
        foreign = inspect(conn).get_foreign_keys("meeting_item_allocation")
        keys = {col for constraint in foreign for col in constraint["constrained_columns"]}
        for col, table in (("target_task_id", "project_task"), ("target_conclusion_id", "project_fact")):
            if col not in keys:
                conn.exec_driver_sql(
                    f"ALTER TABLE meeting_item_allocation ADD FOREIGN KEY ({col}) REFERENCES {table}(id)"
                )


def minute_constraint(conn):
    rule = """length(meeting_hour)=5 AND substr(meeting_hour,1,2) BETWEEN '00' AND '23'
        AND substr(meeting_hour,1,1) BETWEEN '0' AND '2' AND substr(meeting_hour,2,1) BETWEEN '0' AND '9'
        AND substr(meeting_hour,3,1)=':' AND substr(meeting_hour,4,1) BETWEEN '0' AND '5'
        AND substr(meeting_hour,5,1) BETWEEN '0' AND '9'"""
    if conn.dialect.name == "mysql":
        checks = inspect(conn).get_check_constraints("meeting")
        if any(c["name"] == "meeting_minute_clock" for c in checks):
            return
        quote = conn.dialect.identifier_preparer.quote
        drop = [f"DROP CHECK {quote(c['name'])}" for c in checks if "meeting_hour" in c["sqltext"].lower()]
        conn.exec_driver_sql(
            "ALTER TABLE meeting " + ", ".join(drop + [f"ADD CONSTRAINT meeting_minute_clock CHECK ({rule})"])
        )
    else:
        original = conn.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='meeting'"
        ).scalar_one()
        ddl, count = re.subn(
            r"CHECK\s*\(\s*meeting_hour\s+IN\s*\([^)]*\)\s*\)", "CHECK (" + rule + ")", original, flags=re.I
        )
        if not count:
            return
        ddl = re.sub(
            r'^CREATE TABLE\s+(?:"meeting"|meeting)',
            "CREATE TABLE meeting_minute_upgrade",
            ddl,
            count=1,
            flags=re.I,
        )
        indexes = (
            conn.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE tbl_name='meeting' AND type IN ('index','trigger') AND sql IS NOT NULL"
            )
            .scalars()
            .all()
        )
        conn.exec_driver_sql(ddl)
        conn.exec_driver_sql("INSERT INTO meeting_minute_upgrade SELECT * FROM meeting")
        conn.exec_driver_sql("DROP TABLE meeting")
        conn.exec_driver_sql("ALTER TABLE meeting_minute_upgrade RENAME TO meeting")
        for sql in indexes:
            conn.exec_driver_sql(sql)
        if conn.exec_driver_sql("PRAGMA foreign_key_check").first():
            raise RuntimeError("分钟精度迁移后出现无效外键")


def backfill(session):
    from app.services.project_ledger import code, empty_state, values
    from app.schemas.projects import TaskPayload

    for link in session.scalars(select(MeetingProject).where(MeetingProject.relation_source == "confirmed")):
        meeting = session.get(Meeting, link.meeting_id)
        session.add(
            ProjectEvent(
                project_id=link.project_id,
                action="add_meeting",
                source_kind="meeting",
                meeting_id=meeting.id,
                target_title=meeting.title,
                after_snapshot={"id": meeting.id, "title": meeting.title},
                created_at=link.confirmed_at or link.created_at,
            )
        )
    for kind, model, changes, target in (
        ("task", ProjectTask, TaskChange, TaskChange.target_task_id),
        ("conclusion", ProjectFact, FactChange, FactChange.target_fact_id),
    ):

        def fields(raw):
            if raw is None:
                return None
            if kind == "task":
                return {k: v for k, v in raw.items() if k in TaskPayload.model_fields or k == "deleted"}
            mapping = {"current_value": "content", "conflict_notes": "note", "deleted": "deleted"}
            result = {dest: raw[src] for src, dest in mapping.items() if src in raw}
            if "status" in raw:
                result.update(legacy_status=raw["status"], deleted=raw["status"] == "archived")
            return result

        for entity in session.scalars(select(model)):
            if kind == "conclusion" and entity.status == "archived":
                entity.deleted = True
            origin = (
                session.get(MinutesItem, entity.origin_minutes_item_id)
                if entity.origin_minutes_item_id
                else None
            )
            rows = session.scalars(
                select(changes)
                .where(target == entity.id, changes.status.in_(("applied", "withdrawn")))
                .order_by(changes.resolved_at, changes.id)
            ).all()
            if not rows or rows[0].before_snapshot is not None:
                # 早期原型可能只留下更新快照。已知历史优先；缺少精确旧值时只补标识和默认值。
                baseline = (
                    (
                        empty_state(kind, origin.content if origin else entity.title)
                        | fields(rows[0].before_snapshot)
                    )
                    if rows
                    else values(kind, entity)
                )
                mid = session.get(Minutes, origin.minutes_id).meeting_id if origin else None
                session.add(
                    ProjectEvent(
                        project_id=entity.project_id,
                        action="create_" + kind,
                        source_kind="meeting" if mid else "manual",
                        meeting_id=mid,
                        source_minutes_item_id=origin.id if origin else None,
                        source_item_type=origin.item_type if origin else None,
                        source_content=origin.content if origin else None,
                        source_refs=origin.source_refs if origin else [],
                        target_title=baseline.get("title") or baseline.get("content") or entity.title,
                        target_code=code(kind, entity),
                        after_snapshot=baseline,
                        patch=baseline,
                        created_at=entity.created_at,
                        **{kind + "_id": entity.id},
                    )
                )
            for change in rows:
                before, after = fields(change.before_snapshot), fields(change.after_snapshot) or {}
                item = (
                    session.get(MinutesItem, change.source_minutes_item_id)
                    if change.source_minutes_item_id
                    else None
                )
                review = session.get(ProjectReview, change.review_id) if change.review_id else None
                mid = review.meeting_id if review else None
                action = ("create_" if before is None else "update_") + kind
                patch = {k: v for k, v in after.items() if before is None or before.get(k) != v}
                if change.change_type == "migrated_out":
                    action, patch = "delete_task", None
                elif change.change_type == "migrated_in":
                    action, patch = "create_task", None
                event = ProjectEvent(
                    project_id=change.project_id,
                    action=action,
                    source_kind="meeting" if mid else "manual",
                    meeting_id=mid,
                    source_minutes_item_id=item.id if item else None,
                    source_item_type=item.item_type if item else None,
                    source_content=item.content if item else None,
                    target_code=code(kind, entity),
                    target_title=after.get("title") or after.get("content") or entity.title,
                    source_refs=change.source_refs or [],
                    patch=patch,
                    before_snapshot=before,
                    after_snapshot=after,
                    active=change.status == "applied",
                    created_at=change.resolved_at or change.created_at,
                    **{kind + "_id": entity.id},
                )
                session.add(event)
                if event.active and patch is not None and change.project_id != entity.project_id:
                    # 老版迁移任务保留 ID。原项目留历史，当前项目持有可撤回的贡献。
                    event.active = False
                    event = ProjectEvent(
                        **{
                            c.name: getattr(event, c.name)
                            for c in ProjectEvent.__table__.columns
                            if c.name not in ("id", "project_id", "active", "affected_items")
                        },
                        project_id=entity.project_id,
                        active=True,
                    )
                    session.add(event)
                if item and event.active and mid:
                    row = session.scalar(
                        select(MeetingItemAllocation).filter_by(
                            minutes_item_id=item.id, project_id=event.project_id, status="confirmed"
                        )
                    )
                    if row:
                        row.minutes_revision = review.minutes_revision
                        row.target_action = action
                        row.proposed_payload = {
                            k: v for k, v in patch.items() if k not in ("legacy_status", "deleted")
                        }
                        setattr(row, "target_" + kind + "_id", entity.id)


def upgrade(conn):
    for migration in (LEDGER, LEDGER.with_name("004_system_meeting_deletion.sql"),
                      LEDGER.with_name("005_background_tasks_and_guards.sql"),
                      LEDGER.with_name("006_phase3_decisions.sql")):
        sql = migration.read_text(encoding="utf-8")
        checksum = sha256(sql.encode()).hexdigest()
        old = conn.scalar(text("SELECT checksum FROM schema_migration WHERE version=:v"), {"v": migration.stem})
        if old:
            if old != checksum:
                raise RuntimeError("项目台账迁移校验和不一致")
            continue
        if migration == LEDGER:
            minute_constraint(conn)
            add_columns(conn)
        for statement in sql.split(";"):
            if statement.strip():
                conn.exec_driver_sql(statement)
        if migration.stem == "006_phase3_decisions":
            # MySQL 忽略列级 REFERENCES，单独添加外键。检查已完成步骤以便中断后重跑。
            if "topic_id" not in {c["name"] for c in inspect(conn).get_columns("speech_job")}:
                conn.exec_driver_sql("ALTER TABLE speech_job ADD COLUMN topic_id INTEGER REFERENCES decision_topic(id)")
            if conn.dialect.name == "mysql" and not any(
                fk["constrained_columns"] == ["topic_id"] for fk in inspect(conn).get_foreign_keys("speech_job")
            ):
                conn.exec_driver_sql("ALTER TABLE speech_job ADD FOREIGN KEY (topic_id) REFERENCES decision_topic(id)")
        if migration == LEDGER:
            with Session(bind=conn) as session:
                backfill(session)
                session.flush()
        conn.execute(
            text("INSERT INTO schema_migration(version,checksum) VALUES(:v,:c)"), {"v": migration.stem, "c": checksum}
        )
