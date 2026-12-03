"""迁入 PRD 中的早期单项目库。保留旧表作为历史副本，兼容 MySQL DDL 中断重跑。"""
import json

from sqlalchemy import JSON, MetaData, Table, inspect, select

from app.models import Minutes, MinutesItem
from app.models.projects import MeetingItemAllocation, MeetingProject, Project, ProjectReview, ProjectTask, TaskChange


def prepare(conn):
    inspector = inspect(conn)
    tables = set(inspector.get_table_names())
    if "project" not in tables:
        return False
    columns = {c["name"] for c in inspector.get_columns("project")}
    if not ("task_review" in tables or "task_set_revision" in columns or "legacy_project_task" in tables
            or "project_id" in {c["name"] for c in inspector.get_columns("meeting")}):
        return False
    if "task_set_revision" in columns and "state_revision" not in columns:
        conn.exec_driver_sql("ALTER TABLE project RENAME COLUMN task_set_revision TO state_revision")
    for field in ("task_sequence", "fact_sequence"):
        if field not in columns:
            conn.exec_driver_sql(f"ALTER TABLE project ADD COLUMN {field} INTEGER NOT NULL DEFAULT 0")
    for name in ("task_change", "project_task"):
        if name in tables and "legacy_" + name not in tables:
            conn.exec_driver_sql(f"ALTER TABLE {name} RENAME TO legacy_{name}")
    return True


def transfer(conn):
    metadata = MetaData()
    tables = set(inspect(conn).get_table_names())

    def rows(name):
        if name not in tables:
            return []
        source = Table(name, metadata, autoload_with=conn, resolve_fks=False)
        return conn.execute(select(source)).mappings().all()

    def copy(model, row, **mapped):
        # 只携带可识别的历史列。新增列使用 ORM 定义的默认值。
        fields = {k: v for k, v in row.items() if k in model.__table__.columns}
        fields.update(mapped)
        for key, value in fields.items():
            if isinstance(model.__table__.c[key].type, JSON) and isinstance(value, str):
                fields[key] = json.loads(value)
        conn.execute(model.__table__.insert().values(**fields))

    conn.execute(Project.__table__.update().where(Project.description.is_(None)).values(description=""))
    origins = {iid: (mid, hidden is None and confirmation != "unconfirmed" and kind != "question")
               for iid, mid, hidden, confirmation, kind in conn.execute(select(
                   MinutesItem.id, Minutes.meeting_id, MinutesItem.deleted_at, MinutesItem.confirmation_source,
                   MinutesItem.item_type).join(Minutes, Minutes.id == MinutesItem.minutes_id))}
    links = set()
    if "project_id" in {c["name"] for c in inspect(conn).get_columns("meeting")}:
        links.update(conn.exec_driver_sql("SELECT id,project_id FROM meeting WHERE project_id IS NOT NULL").all())
    sequences = {}
    task_projects = {}
    for task in rows("legacy_project_task"):
        pid, iid = task["project_id"], task.get("origin_minutes_item_id")
        mid, active = origins.get(iid, (None, False))
        copy(ProjectTask, task, last_source_meeting_id=task.get("last_source_meeting_id") or mid)
        task_projects[task["id"]] = pid
        number = int(task["task_code"].removeprefix("T-"))
        sequences[pid] = max(sequences.get(pid, 0), number)
        if mid is not None:
            if active:
                links.add((mid, pid))
            copy(MeetingItemAllocation, {}, meeting_id=mid, minutes_item_id=iid, project_id=pid,
                 status="confirmed" if active else "superseded", confirmed_at=task.get("created_at"))
    for pid, value in sequences.items():
        conn.execute(Project.__table__.update().where(Project.id == pid).values(task_sequence=value))
    for mid, pid in links:
        copy(MeetingProject, {}, meeting_id=mid, project_id=pid, relation_source="confirmed")

    reviews = {}
    for review in rows("task_review"):
        base = review["base_task_set_revision"]
        copy(ProjectReview, review, base_state_revision=base, expected_state_revision=review["expected_task_set_revision"],
             allocation_revision=0)
        reviews[review["id"]] = review["project_id"]
    for change in rows("legacy_task_change"):
        rid = change.get("review_id", change.get("task_review_id"))
        pid = change.get("project_id") or reviews.get(rid) or task_projects.get(change.get("target_task_id"))
        if pid is None:
            raise RuntimeError("早期任务变更缺少项目、批次和目标任务，无法安全迁入")
        resolved = change.get("resolved_at")
        if not resolved and change.get("status") in ("applied", "rejected"):
            resolved = change.get("created_at")
        copy(TaskChange, change, review_id=rid, project_id=pid, resolved_at=resolved)
