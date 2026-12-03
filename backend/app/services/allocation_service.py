"""以纪要和归属版本保护项目拆分，同组新建建议跨请求复用。"""
from sqlalchemy import select

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import MinutesItem
from app.models.projects import MeetingDraftProject, MeetingItemAllocation, MeetingProject, Project, ProjectTask
from app.schemas.projects import AllocationsOut
from . import project_llm
from .meeting_service import audit, meeting_row, minutes_row
from .project_store import invalid, invalidate, link_project, project_row, remember, replay, stale


def current(session, meeting):
    minutes = minutes_row(session, meeting.id)
    if not minutes or minutes.status != "saved" or minutes.needs_regenerate:
        raise stale()
    items = session.scalars(select(MinutesItem).where(MinutesItem.minutes_id == minutes.id,
        MinutesItem.deleted_at.is_(None), MinutesItem.confirmation_source != "unconfirmed",
        MinutesItem.item_type.in_(("conclusion", "action_item"))).order_by(MinutesItem.id)).all()
    return minutes, {i.id: i for i in items}


def entries(session, mid):
    return {a.minutes_item_id: a for a in session.scalars(select(MeetingItemAllocation).filter_by(meeting_id=mid))}


def output(session, meeting):
    minutes, items = current(session, meeting)
    allocation = entries(session, meeting.id)
    rows = []
    for iid, item in items.items():
        row = allocation.get(iid)
        if row and row.status == "superseded":
            row = None
        rows.append(dict(minutes_item_id=iid, item_type=item.item_type, content=item.content,
            status=row.status if row else "unassigned", project_id=row.project_id if row else None,
            proposed_new_project_name=row.proposed_new_project_name if row else None, draft_key=row.draft_key if row else None))
    return AllocationsOut(meeting_id=meeting.id, allocation_revision=meeting.allocation_revision,
                          minutes_revision=minutes.revision_no, allocations=rows)


def suggest(db, config, mid):
    with db.read() as session:
        meeting = meeting_row(session, mid)
        minutes, items = current(session, meeting)
        previous = entries(session, mid)
        pending = [i for i in items.values() if i.id not in previous or previous[i.id].status in ("superseded", "suggested")]
        if not pending:
            return output(session, meeting)
        token = (minutes.revision_no, meeting.allocation_revision)
        rid = minutes.id
        context = dict(title=meeting.title,
            items=[dict(id=i.id, content=i.content, item_type=i.item_type, quotes=[r["quote"] for r in i.source_refs]) for i in pending],
            projects=[dict(id=p.id, name=p.name, description=p.description) for p in session.scalars(select(Project).filter_by(deleted=False))],
            linked_project_ids=session.scalars(select(MeetingProject.project_id).join(Project).where(
                MeetingProject.meeting_id == mid, Project.deleted.is_(False))).all())
    suggestions = project_llm.suggest(db, config, rid, context)
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True)
        minutes, _ = current(session, meeting)
        if (minutes.revision_no, meeting.allocation_revision) != token:
            raise stale()
        allocation = entries(session, mid)
        for suggestion in suggestions.allocations:
            if suggestion.project_id is not None:
                project_row(session, suggestion.project_id, lock=True)
                link_project(session, mid, suggestion.project_id, "candidate")
            row = allocation.get(suggestion.minutes_item_id) or MeetingItemAllocation(meeting_id=mid, minutes_item_id=suggestion.minutes_item_id)
            row.project_id, row.draft_key = suggestion.project_id, suggestion.draft_key
            row.proposed_new_project_name, row.status = suggestion.proposed_new_project_name, "suggested"
            session.add(row)
        return output(session, meeting)


def confirm(db, mid, body):
    scope = f"allocation_confirm:{mid}"
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True)
        digest, cached = replay(session, scope, body)
        if cached:
            return cached
        minutes, items = current(session, meeting)
        if (minutes.revision_no, meeting.allocation_revision) != (body.expected_minutes_revision, body.expected_allocation_revision):
            raise stale()
        ids = [a.minutes_item_id for a in body.allocations]
        drafts = {d.draft_key: d for d in body.new_projects}
        if len(set(ids)) != len(ids) or set(ids) - items.keys() or len(drafts) != len(body.new_projects):
            raise invalid("条目越界或编号重复")
        allocation = entries(session, mid)
        for choice in body.allocations:
            pid = choice.project_id
            if choice.decision == "assign_new":
                mapping = session.scalar(select(MeetingDraftProject).filter_by(meeting_id=mid, draft_key=choice.draft_key))
                if mapping:
                    pid = mapping.project_id
                else:
                    draft = drafts.get(choice.draft_key)
                    if not draft:
                        raise invalid("请提供新建项目的名称及建议编号")
                    project = Project(name=draft.name, description=draft.description)
                    session.add(project)
                    session.flush()
                    pid = project.id
                    session.add(MeetingDraftProject(meeting_id=mid, draft_key=choice.draft_key, project_id=pid))
            iid = choice.minutes_item_id
            old = session.scalar(select(ProjectTask).filter_by(origin_minutes_item_id=iid))
            if old and old.project_id != pid:
                raise AppError(409, 40903, "已有项目任务，请使用任务迁移接口", {
                    "task_id": old.id, "source_project_id": old.project_id, "expected_task_revision": old.revision_no,
                    "expected_source_state_revision": session.get(Project, old.project_id).state_revision})
            if pid is not None:
                project_row(session, pid, lock=True)
                link_project(session, mid, pid)
            row = allocation.get(iid) or MeetingItemAllocation(meeting_id=mid, minutes_item_id=iid)
            row.project_id, row.draft_key, row.proposed_new_project_name = pid, choice.draft_key, None
            row.status, row.confirmed_at = ("confirmed" if pid else "unassigned"), utcnow()
            session.add(row)
        meeting.allocation_revision += 1
        invalidate(session, meeting_id=mid)
        audit(session, "meeting", mid, "allocation_update", None, body.model_dump(mode="json"))
        return remember(session, scope, body, digest, output(session, meeting))
