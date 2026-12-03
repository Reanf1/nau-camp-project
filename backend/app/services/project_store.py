"""项目读模型、版本失效、出处及防重。同一项目的写入先锁项目行。"""
from datetime import datetime
from hashlib import sha256
import json

from sqlalchemy import select, update

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import IdempotencyRecord, Meeting, MeetingDocument, Minutes, MinutesItem
from app.models.projects import (FactChange, MeetingItemAllocation, MeetingProject, Project, ProjectFact,
                                 ProjectReview, ProjectTask, TaskChange)
from app.schemas.api import ProjectItemSync, ProjectRef
from app.schemas.projects import ChangeOut, FactOut, ProjectDetail, ProjectOut, ReviewOut, TaskOut


ACTIVE = ("generating", "pending", "partially_resolved")
ENTITY = {"task": (ProjectTask, TaskChange, TaskOut), "fact": (ProjectFact, FactChange, FactOut)}
ASSIGNMENT_FIELDS = ("owner", "owner_status", "due_date", "due_date_raw", "due_date_status", "due_time_display")


def stale():
    return AppError(409, 40903, "上游版本已变化，请刷新后重新比对")


def invalid(message):
    return AppError(422, 42213, message)


def conflict():
    return AppError(409, 40907, "变更目标或统计口径冲突")


def project_row(session, pid, lock=False):
    row = session.get(Project, pid, with_for_update=lock, populate_existing=lock)
    if not row or row.deleted:
        raise AppError(404, 40401, "项目不存在或已删除")
    return row


def link_project(session, mid, pid, source="confirmed"):
    link = session.scalar(select(MeetingProject).filter_by(meeting_id=mid, project_id=pid))
    if not link:
        link = MeetingProject(meeting_id=mid, project_id=pid, relation_source=source)
        session.add(link)
    if source == "confirmed":
        link.relation_source, link.confirmed_at = source, utcnow()
    return link


def invalidate(session, *, meeting_id=None, project_id=None, except_review=None):
    query = select(ProjectReview.id).where(ProjectReview.status.in_(ACTIVE))
    if meeting_id is not None:
        query = query.where(ProjectReview.meeting_id == meeting_id)
    if project_id is not None:
        query = query.where(ProjectReview.project_id == project_id)
    if except_review is not None:
        query = query.where(ProjectReview.id != except_review)
    ids = session.scalars(query).all()
    if ids:
        for change in (TaskChange, FactChange):
            session.execute(update(change).where(change.review_id.in_(ids), change.status == "pending").values(status="stale"))
        session.execute(update(ProjectReview).where(ProjectReview.id.in_(ids)).values(status="stale", attempt_id=None,
                                                                                    lease_expires_at=None))


def supersede(session, mid, item_ids=None):
    q = update(MeetingItemAllocation).where(MeetingItemAllocation.meeting_id == mid)
    if item_ids is not None:
        q = q.where(MeetingItemAllocation.minutes_item_id.in_(item_ids))
    session.execute(q.values(status="superseded"))


def replay(session, scope, body):
    digest = sha256(json.dumps(body.model_dump(mode="json", exclude_unset=False), sort_keys=True,
                               ensure_ascii=False).encode()).hexdigest()
    record = session.scalar(select(IdempotencyRecord).filter_by(scope=scope, request_id=body.request_id))
    if record and record.request_hash != digest:
        raise AppError(409, 40906, "相同请求编号对应不同参数")
    return digest, record.response_body_json if record else None


def remember(session, scope, body, digest, result):
    session.add(IdempotencyRecord(scope=scope, request_id=body.request_id, request_hash=digest, status="success",
                                  response_status=200, response_body_json=result.model_dump(mode="json")))
    return result


def refs_with_meetings(session, refs):
    ids = {r["document_id"] for r in refs}
    meetings = dict(session.execute(select(MeetingDocument.id, MeetingDocument.meeting_id)
                                    .where(MeetingDocument.id.in_(ids))).all()) if ids else {}
    return [ProjectRef.model_validate({**r, "meeting_id": meetings[r["document_id"]]}).model_dump(exclude_none=True)
            for r in refs]


def snapshot(entity):
    fields = (c.name for c in entity.__table__.columns if c.name not in ("created_at", "updated_at"))
    result = {k: getattr(entity, k) for k in fields}
    if result.get("due_date"):
        result["due_date"] = result["due_date"].isoformat()
    return result


def entity_out(session, kind, entity):
    meeting = session.get(Meeting, entity.last_source_meeting_id) if entity.last_source_meeting_id else None
    return ENTITY[kind][2](**snapshot(entity), created_at=entity.created_at, updated_at=entity.updated_at,
                           last_source_meeting_title=meeting.title if meeting else None,
                           last_source_meeting_deleted=bool(meeting and meeting.deleted))


def change_out(session, change):
    kind = "task" if isinstance(change, TaskChange) else "fact"
    values = {k: getattr(change, k) for k in ChangeOut.model_fields if hasattr(change, k)}
    values["source_refs"] = refs_with_meetings(session, change.source_refs)
    return ChangeOut(**values, entity_type=kind)


def review_out(session, review):
    values = {k: getattr(review, k) for k in ReviewOut.model_fields if hasattr(review, k)}
    for kind, (_, change, _) in ENTITY.items():
        rows = session.scalars(select(change).filter_by(review_id=review.id).order_by(change.ordinal))
        values[kind + "_changes"] = [change_out(session, c) for c in rows]
    return ReviewOut(**values)


def sync_task(session, task):
    if task.origin_minutes_item_id:
        item = session.get(MinutesItem, task.origin_minutes_item_id)
        if item.item_type != "action_item":
            return
        item.status = {"todo": "open", "in_progress": "in_progress", "done": "done", "cancelled": "cancelled"}[task.status]
        for field in ASSIGNMENT_FIELDS:
            setattr(item, field, getattr(task, field))


def card_links(session, ids):
    if not ids:
        return {}
    links = {}
    tasks = select(ProjectTask, Project.name).join(Project).where(Project.deleted.is_(False),
                                                                  ProjectTask.origin_minutes_item_id.in_(ids))
    for task, name in session.execute(tasks):
        links[task.origin_minutes_item_id, "action_item"] = ProjectItemSync(project_id=task.project_id, project_name=name,
            entity_type="task", task_id=task.id, task_code=task.task_code, status=task.status, progress_note=task.progress_note)
    changed = select(FactChange.target_fact_id, FactChange.source_minutes_item_id).where(
        FactChange.source_minutes_item_id.in_(ids), FactChange.status == "applied")
    sources = {}
    for fid, iid in session.execute(changed):
        sources.setdefault(fid, set()).add(iid)
    facts = select(ProjectFact, Project.name).join(Project).where(Project.deleted.is_(False),
        ProjectFact.status != "archived", (ProjectFact.origin_minutes_item_id.in_(ids) | ProjectFact.id.in_(sources)))
    for fact, name in session.execute(facts.order_by(ProjectFact.updated_at, ProjectFact.id)):
        for iid in sources.get(fact.id, set()) | {fact.origin_minutes_item_id}:
            if iid in ids:
                links[iid, "conclusion"] = ProjectItemSync(project_id=fact.project_id, project_name=name, entity_type="fact",
                    fact_id=fact.id, fact_code=fact.fact_code, status=fact.status,
                    current_value=fact.current_value, conflict_notes=fact.conflict_notes)
    return links


def detail(session, project):
    meetings = []
    query = select(Meeting, MeetingProject.relation_source).join(MeetingProject).where(
        MeetingProject.project_id == project.id, Meeting.deleted.is_(False)).order_by(Meeting.id.desc())
    for meeting, relation in session.execute(query):
        minutes = session.scalar(select(Minutes).filter_by(meeting_id=meeting.id))
        latest = session.scalar(select(ProjectReview).filter_by(project_id=project.id, meeting_id=meeting.id)
                                .order_by(ProjectReview.id.desc()).limit(1))
        needs = bool(minutes and (minutes.needs_regenerate or (relation == "confirmed" and
            (not latest or latest.status in ("failed", "stale") or latest.minutes_revision != minutes.revision_no
             or latest.allocation_revision != meeting.allocation_revision))))
        meetings.append(dict(id=meeting.id, title=meeting.title, relation_source=relation, needs_resync=needs))
    return ProjectDetail(**ProjectOut.model_validate(project).model_dump(), meetings=meetings)


def soft_delete(session, project):
    invalidate(session, project_id=project.id)
    project.deleted = True
    mids = select(MeetingProject.meeting_id).where(MeetingProject.project_id == project.id)
    affected = session.scalars(select(Meeting.id).where(Meeting.id.in_(mids), Meeting.deleted.is_(False))).all()
    session.execute(update(MeetingItemAllocation).where(MeetingItemAllocation.project_id == project.id)
                    .values(status="superseded"))
    if affected:
        session.execute(update(Meeting).where(Meeting.id.in_(affected)).values(allocation_revision=Meeting.allocation_revision+1))
        for mid in affected:
            invalidate(session, meeting_id=mid)


def history(session, pid=None, tid=None):
    results = []
    for kind, (_, change, _) in ENTITY.items():
        if tid is not None and kind != "task":
            continue
        query = select(change).where(change.status.in_(("applied", "withdrawn")))
        query = query.where(change.project_id == pid) if pid is not None else query.where(change.target_task_id == tid)
        results.extend(change_out(session, c) for c in session.scalars(query))
    return sorted(results, key=lambda c: (c.resolved_at or datetime.min, c.id), reverse=True)
