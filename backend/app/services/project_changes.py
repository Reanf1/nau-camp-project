"""变更发布、人工更正和任务迁移；同一次确认里的所有变更共享一个事务。"""
from datetime import date

from sqlalchemy import func, select

from app.db.base import utcnow
from app.models import Meeting, Minutes, MinutesItem
from app.models.projects import MeetingItemAllocation, Project, ProjectEvent, ProjectFact, ProjectTask, TaskChange
from . import project_ledger as ledger
from .meeting_service import audit, meeting_row
from .project_store import (ASSIGNMENT_FIELDS, ENTITY, conflict, entity_out, invalid, invalidate,
                            project_row, remember, replay, snapshot, stale)


def next_code(project, kind):
    field = kind + "_sequence"
    value = getattr(project, field) + 1
    setattr(project, field, value)
    return f"{'T' if kind == 'task' else 'F'}-{value:03d}"


def clean_payload(model):
    payload = model.model_dump(mode="json", exclude_unset=True, exclude_none=True)
    if payload.get("fact_type") not in (None, "metric"):
        payload.pop("metric_key", None)
    elif payload.get("metric_key"):
        payload["metric_key"] = payload["metric_key"].strip().lower().replace(" ", "_")
    return payload


def prior_refs(session, kind, target_id):
    _, change, _ = ENTITY[kind]
    target = getattr(change, "target_" + kind + "_id")
    rows = session.scalars(select(change).where(target == target_id, change.status == "applied")
                           .order_by(change.resolved_at.desc(), change.id.desc()))
    refs = next((c.source_refs for c in rows if c.source_refs), [])
    if refs:
        return refs
    entity_id = ProjectEvent.task_id if kind == "task" else ProjectEvent.conclusion_id
    events = session.scalars(select(ProjectEvent).where(entity_id == target_id, ProjectEvent.active.is_(True))
                            .order_by(ProjectEvent.id.desc()))
    return next((e.source_refs for e in events if e.source_refs), [])


def apply(session, project, kind, change, target, payload, request_id, mid, *, new=False):
    """按当前实体合并补丁，保留发布前后快照。调用方已持有项目锁。"""
    entity, _, _ = ENTITY[kind]
    item = session.get(MinutesItem, change.source_minutes_item_id) if change.source_minutes_item_id else None
    values = dict(payload)
    if new:
        if item and kind == "task" and item.item_type != "action_item":
            raise invalid("结论不能创建任务")
        if not values.get("title") and item:
            values["title"] = item.content[:255]
        if not values.get("title"):
            raise invalid("新建记录需要标题")
        if kind == "task" and item:
            if session.scalar(select(ProjectTask.id).filter_by(origin_minutes_item_id=item.id)):
                raise conflict()
            values.setdefault("status", {"open": "todo", "in_progress": "in_progress", "done": "done",
                                         "cancelled": "cancelled"}.get(item.status, "todo"))
            for field in ASSIGNMENT_FIELDS:
                values.setdefault(field, getattr(item, field))
        target = entity(project_id=project.id, origin_minutes_item_id=item.id if item else None,
                        **{kind + "_code": next_code(project, kind)})
        session.add(target)
    ledger_kind = "task" if kind == "task" else "conclusion"
    previous = None if new else ledger.values(ledger_kind, target)
    before = None if new else snapshot(target)
    if kind == "fact":
        fact_type = values.get("fact_type") or target.fact_type
        key = values.get("metric_key") or target.metric_key
        if not fact_type or (new and not values.get("current_value")):
            raise invalid("事实必须包含类型和当前值")
        if fact_type == "metric":
            if not key:
                raise invalid("统计事实必须有 metric_key")
            if target.metric_key and key != target.metric_key:
                raise conflict()
            # 新实体仍缺必填字段，在完整填充之前禁止查询触发 autoflush。
            with session.no_autoflush:
                existing = session.scalar(select(ProjectFact).filter_by(project_id=project.id, metric_key=key))
            if existing and existing.id != target.id:
                raise conflict()
            values["metric_key"] = key
        else:
            values["metric_key"] = None
        if change.change_type == "mark_conflict" and not new:
            disputed = values.pop("current_value", None)
            values.update(status="conflict", conflict_notes=values.get("conflict_notes") or disputed or change.change_reason)
            refs = [*prior_refs(session, kind, target.id), *change.source_refs]
            change.source_refs = [r for i, r in enumerate(refs) if r not in refs[:i]]
        elif not new and change.change_type in ("resolve", "archive", "restore"):
            values["status"] = {"resolve": "resolved", "archive": "archived", "restore": "active"}[change.change_type]
    else:
        if change.change_type in ("complete", "cancel", "progress_update") and not new:
            values["status"] = {"complete": "done", "cancel": "cancelled", "progress_update": "in_progress"}[change.change_type]
        for field in ("owner", "due_date"):
            presence = field + "_status"
            if field in payload and presence not in payload:
                values[presence] = "explicit" if payload[field] else "unmentioned"
            if values.get(presence) in ("unmentioned", "tbd"):
                values[field] = None
        if isinstance(values.get("due_date"), str):
            values["due_date"] = date.fromisoformat(values["due_date"])
        if "due_time_display" not in payload:
            if "due_date" in values and ("due_date" in payload or "due_date_status" in payload):
                values["due_time_display"] = str(values["due_date"]) if values["due_date"] else values.get("due_date_raw")
            elif "due_date_raw" in payload:
                values["due_time_display"] = values["due_date_raw"]
        for field in ("owner", "due_date"):
            if values.get(field + "_status") == "explicit" and not values.get(field, getattr(target, field)):
                raise invalid("已明确的负责人或日期必须填写具体值")
    for field, value in values.items():
        setattr(target, field, value)
    if kind == "fact":
        target.deleted = target.status == "archived"
    if mid is not None:
        target.last_source_meeting_id = mid
    if not new:
        target.revision_no += 1
    session.flush()
    setattr(change, "target_" + kind + "_id", target.id)
    change.before_snapshot, change.after_snapshot = before, snapshot(target)
    change.resolve_request_id, change.status, change.resolved_at = request_id, "applied", utcnow()
    after = ledger.values(ledger_kind, target)
    patch = {k: v for k, v in after.items() if new or previous.get(k) != v}
    # 兼容历史审批时，显式重申的字段也是该场会议的贡献。
    if kind == "task":
        patch.update({k: after[k] for k in values if k in after})
    else:
        for old, key in (("current_value", "content"), ("conflict_notes", "note")):
            if old in values:
                patch[key] = after[key]
        patch["legacy_status"] = target.status
    session.add(ProjectEvent(project_id=project.id, action=("create_" if new else "update_") + ledger_kind,
        source_kind="meeting" if mid is not None else "manual", meeting_id=mid,
        source_minutes_item_id=item.id if item else None, source_item_type=item.item_type if item else None,
        source_content=item.content if item else None, target_title=after.get("title", after.get("content")),
        target_code=ledger.code(ledger_kind,target), source_refs=change.source_refs, before_snapshot=previous,
        after_snapshot=after, patch=patch, **{ledger_kind + "_id": target.id}))
    return target


def manual(db, pid, body):
    scope = f"project_manual:{pid}"
    with db.write() as session:
        project = project_row(session, pid, lock=True)
        digest, cached = replay(session, scope, body)
        if cached:
            return cached
        if project.state_revision != body.expected_state_revision:
            raise stale()
        kind = body.entity_type
        entity, model, _ = ENTITY[kind]
        target = session.get(entity, body.target_id) if body.target_id is not None else None
        if body.target_id is not None and (not target or target.deleted or target.project_id != pid):
            raise invalid("目标不属于本项目")
        payload = clean_payload(body.payload)
        if not payload:
            raise invalid("请填写补录内容")
        change = model(project_id=pid, change_type="manual_edit" if target else "create",
                       change_reason=body.change_reason, proposed_payload=payload, source_refs=[])
        session.add(change)
        target = apply(session, project, kind, change, target, payload, body.request_id, None, new=target is None)
        project.state_revision += 1
        invalidate(session, project_id=pid)
        audit(session, "project", pid, "manual_project_change", change.before_snapshot, change.after_snapshot)
        return remember(session, scope, body, digest, entity_out(session, kind, target))


def migrate(db, tid, body):
    scope = f"task_migrate:{tid}"
    with db.write() as session:
        # 先锁来源会议，再按编号锁两个项目，与归属/审批保持一致。
        task = session.get(ProjectTask, tid)
        if not task or task.deleted:
            raise invalid("任务不存在")
        item = session.get(MinutesItem, task.origin_minutes_item_id) if task.origin_minutes_item_id else None
        meeting = meeting_row(session, session.get(Minutes, item.minutes_id).meeting_id,
                              lock=True, include_deleted=True) if item else None
        source_id = task.project_id
        # 原项目已软删时，仍可将已建任务从其历史归属迁出。
        projects = {p: session.get(Project, p, with_for_update=True) for p in sorted({source_id, body.target_project_id})}
        session.refresh(task, with_for_update=True)
        digest, cached = replay(session, scope, body)
        if cached:
            return cached
        source, dest = projects[source_id], projects[body.target_project_id]
        if not dest or dest.deleted:
            raise invalid("迁入项目不存在或已删除")
        if source.id == dest.id:
            raise invalid("迁入项目与原项目相同")
        if (task.project_id, task.revision_no, source.state_revision, dest.state_revision) != (
                source_id, body.expected_task_revision, body.expected_source_state_revision, body.expected_target_state_revision):
            raise stale()
        before = snapshot(task)
        refs = prior_refs(session, "task", tid)
        task.project_id, task.task_code = dest.id, next_code(dest, "task")
        task.revision_no += 1
        if item and not meeting.deleted and item.deleted_at is None and item.confirmation_source != "unconfirmed":
            ledger.link(session, dest, meeting, "manual")
            allocation = session.scalar(select(MeetingItemAllocation).filter_by(minutes_item_id=item.id))
            if allocation is None:
                allocation = MeetingItemAllocation(meeting_id=meeting.id, minutes_item_id=item.id)
                session.add(allocation)
            allocation.project_id, allocation.status, allocation.confirmed_at = dest.id, "confirmed", utcnow()
            allocation.draft_key = allocation.proposed_new_project_name = None
            meeting.allocation_revision += 1
            invalidate(session, meeting_id=meeting.id)
        after = snapshot(task)
        # 条目 ID 保留。迁出与迁入留痕，只迁移生效贡献，撤会时可继续逐字段回滚。
        contributions = session.scalars(ledger.contribution_query(source.id).where(ProjectEvent.task_id == tid)
                                        .order_by(func.coalesce(ProjectEvent.sequence_no,ProjectEvent.id),ProjectEvent.id)).all()
        for event in contributions:
            event.active = False
            copy = {key: getattr(event, key) for key in ("action", "source_kind", "meeting_id",
                "source_minutes_item_id", "source_item_type", "source_content", "target_title", "source_refs",
                "patch", "before_snapshot", "after_snapshot", "created_at")}
            session.add(ProjectEvent(project_id=dest.id, task_id=tid, target_code=task.task_code, **copy))
            if event.meeting_id:
                linked_meeting = session.get(Meeting, event.meeting_id)
                ledger.link(session,dest,linked_meeting,"manual")
                allocation = session.scalar(select(MeetingItemAllocation).filter_by(minutes_item_id=event.source_minutes_item_id))
                if allocation and allocation.project_id == source.id:
                    allocation.project_id = dest.id
                    linked_meeting.allocation_revision += 1
                    invalidate(session, meeting_id=linked_meeting.id)
        for p, action, old, new in ((source,"delete_task",before,None),(dest,"create_task",None,after)):
            session.add(ProjectEvent(project_id=p.id, action=action, source_kind="manual", task_id=tid,
                target_code=(old or new)["task_code"], target_title=task.title, source_refs=refs,
                before_snapshot=old, after_snapshot=new))
        for project, mode in ((source, "migrated_out"), (dest, "migrated_in")):
            session.add(TaskChange(project_id=project.id, target_task_id=tid, change_type=mode, status="applied",
                before_snapshot=before, after_snapshot=after, source_refs=refs, resolve_request_id=body.request_id,
                change_reason=body.change_reason, resolved_at=utcnow()))
            project.state_revision += 1
            invalidate(session, project_id=project.id)
        audit(session, "project", source.id, "task_migrate", before, after)
        return remember(session, scope, body, digest, entity_out(session, "task", task))
