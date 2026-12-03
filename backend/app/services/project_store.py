"""项目读模型、版本失效、出处及防重。同一项目的写入先锁项目行。"""
from hashlib import sha256
import json

from sqlalchemy import select, update

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import IdempotencyRecord, Meeting, MeetingDocument, Minutes
from app.models.projects import (FactChange, MeetingItemAllocation, MeetingProject, Project, ProjectFact,
                                 ProjectEvent, ProjectReview, ProjectTask, TaskChange)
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


def card_links(session, ids):
    if not ids:
        return {}
    links = {}
    sources = select(ProjectEvent, Project.name).join(Project).where(
        Project.deleted.is_(False), ProjectEvent.active.is_(True), ProjectEvent.patch.is_not(None),
        ProjectEvent.source_minutes_item_id.in_(ids)).order_by(ProjectEvent.id)
    for event, name in session.execute(sources):
        key = event.source_minutes_item_id, event.source_item_type
        common = dict(project_id=event.project_id, project_name=name)
        if event.task_id:
            task = session.get(ProjectTask, event.task_id)
            if task and not task.deleted and task.project_id == event.project_id:
                links[key] = ProjectItemSync(**common, entity_type="task", task_id=task.id, task_code=task.task_code,
                                             status=task.status, progress_note=task.progress_note)
        elif event.conclusion_id:
            fact = session.get(ProjectFact, event.conclusion_id)
            if fact and not fact.deleted and fact.status != "archived" and fact.project_id == event.project_id:
                links[key] = ProjectItemSync(**common, entity_type="conclusion", fact_id=fact.id, fact_code=fact.fact_code,
                    conclusion_id=fact.id, conclusion_code="C-" + fact.fact_code.split("-")[-1], status=fact.status,
                    current_value=fact.current_value, conflict_notes=fact.conflict_notes)
    return links


def detail(session, project):
    meetings = []
    query = select(Meeting, MeetingProject).join(MeetingProject).where(
        MeetingProject.project_id == project.id, Meeting.deleted.is_(False)).order_by(Meeting.meeting_date, Meeting.meeting_hour, Meeting.id)
    for meeting, link in session.execute(query):
        minutes = session.scalar(select(Minutes).filter_by(meeting_id=meeting.id))
        latest = session.scalar(select(ProjectReview).filter_by(project_id=project.id, meeting_id=meeting.id)
                                .order_by(ProjectReview.id.desc()).limit(1))
        rows = session.scalars(select(MeetingItemAllocation).filter_by(project_id=project.id, meeting_id=meeting.id)).all()
        outdated_items = any(r.status == "superseded" or
            (r.status == "confirmed" and r.minutes_revision not in (None, minutes.revision_no))
            for r in rows) if minutes else False
        outdated_review = latest and latest.status in ("failed", "stale") and not any(r.target_action for r in rows)
        needs = bool(minutes and (minutes.needs_regenerate or outdated_items or outdated_review))
        meetings.append(dict(id=meeting.id, title=meeting.title, meeting_date=meeting.meeting_date, meeting_hour=meeting.meeting_hour,
                             relation_source=link.relation_source, confirmed_at=link.confirmed_at, needs_resync=needs))
    return ProjectDetail(**ProjectOut.model_validate(project).model_dump(), meetings=meetings)


def soft_delete(session, project):
    invalidate(session, project_id=project.id)
    project.deleted = True
    linked = select(MeetingProject.meeting_id).where(MeetingProject.project_id == project.id)
    direct = MeetingItemAllocation.project_id == project.id
    suggested = MeetingItemAllocation.suggestion["project_id"].as_integer() == project.id
    mids = linked.union(select(MeetingItemAllocation.meeting_id).where(direct | suggested))
    affected = session.scalars(select(Meeting.id).where(Meeting.id.in_(mids), Meeting.deleted.is_(False))).all()
    session.execute(update(MeetingItemAllocation).where(direct).values(status="superseded"))
    session.execute(update(MeetingItemAllocation).where(suggested).values(suggestion=None),
                    execution_options={"synchronize_session": False})
    if affected:
        session.execute(update(Meeting).where(Meeting.id.in_(affected)).values(allocation_revision=Meeting.allocation_revision+1))
        for mid in affected:
            invalidate(session, meeting_id=mid)
