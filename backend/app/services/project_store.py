"""项目读模型、版本失效、出处及防重。涉及会议和项目时统一先锁会议。"""
from hashlib import sha256
import json

from sqlalchemy import delete, select, update

from app.core.errors import AppError
from app.models import IdempotencyRecord, Meeting, MeetingDocument, Minutes, MinutesItem, SchemaMigration
from app.models.projects import MeetingDraftProject, MeetingItemAllocation, MeetingProject, Project, ProjectEvent, ProjectFact, ProjectTask
from app.schemas.api import ProjectItemSync, ProjectRef
from app.schemas.projects import ProjectDetail, ProjectOut


def stale():
    return AppError(409, 40903, "上游版本已变化，请刷新后重新确认归属")


def invalid(message):
    return AppError(422, 42213, message)


def project_row(session, pid, lock=False):
    row = session.get(Project, pid, with_for_update=lock, populate_existing=lock)
    if not row or row.deleted:
        raise AppError(404, 40401, "项目不存在或已删除")
    return row


def check_project_names(session, names, *, exclude_id=None, reused=()):
    """在同一写事务核对整批名称。已绑定的草稿只复用项目，不参与新建。"""
    if not names:
        return
    # 项目表为空时也需要串行化命名。复用始终存在的迁移行，锁随事务结束释放。
    if session.get_bind().dialect.name == "mysql":
        session.execute(select(SchemaMigration.version).filter_by(version="002_phase2_projects")
                        .with_for_update()).scalar_one()
    keys = [name.strip().casefold() for name in names]
    proposed = set(keys) - {name.strip().casefold() for name in reused}
    query = select(Project.name).where(Project.deleted.is_(False), Project.id != exclude_id)
    if len(set(keys)) != len(keys) or any(name.strip().casefold() in proposed for name in session.scalars(query)):
        if exclude_id is not None:
            project_row(session, exclude_id)  # 已删除或不存在的编辑目标优先返回 404。
        raise AppError(409, 40905, "已存在同名项目，请更换名称或归入已有项目")


def supersede(session, mid, item_ids=None):
    q = update(MeetingItemAllocation).where(MeetingItemAllocation.meeting_id == mid)
    if item_ids is not None:
        q = q.where(MeetingItemAllocation.minutes_item_id.in_(item_ids))
    session.execute(q.values(status="superseded"))


def advance_minutes_revision(session, minutes, changed_ids=()):
    # 只延续上一版已同步且来源未变的归属。此前未核对的事项仍停在旧版。
    row = MeetingItemAllocation
    session.execute(update(row).where(
        row.meeting_id == minutes.meeting_id, row.status == "confirmed",
        row.minutes_revision == minutes.revision_no, row.minutes_item_id.not_in(changed_ids),
    ).values(minutes_revision=minutes.revision_no + 1))
    minutes.revision_no += 1


def needs_resync(row, minutes):
    return row.status == "confirmed" and row.minutes_revision not in (None, minutes.revision_no)


def replay(session, scope, body):
    payload = body.model_dump(mode="json")
    # 未传目标版本的旧客户端可重放升级前已成功的归属请求。
    for choice in payload.get("allocations", []):
        if choice.get("expected_target_revision") is None:
            choice.pop("expected_target_revision", None)
    digest = sha256(json.dumps(payload, sort_keys=True,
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


def card_links(session, ids):
    if not ids:
        return {}
    links = {}
    # 保留失源贡献不会恢复原归属，转正后须重新确认归属才显示关联。
    sources = select(ProjectEvent, Project.name).join(Project).join(
        MeetingItemAllocation, MeetingItemAllocation.minutes_item_id == ProjectEvent.source_minutes_item_id
    ).where(
        MeetingItemAllocation.status == "confirmed", MeetingItemAllocation.project_id == ProjectEvent.project_id,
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
    from .stale_items import list_for

    stale_items = list_for(session, pid=project.id)
    stale_meetings = {i.source_meeting_id for i in stale_items}
    meetings = []
    query = select(Meeting, MeetingProject).join(MeetingProject).where(
        MeetingProject.project_id == project.id, Meeting.deleted.is_(False)).order_by(Meeting.meeting_date, Meeting.meeting_hour, Meeting.id)
    for meeting, link in session.execute(query):
        minutes = session.scalar(select(Minutes).filter_by(meeting_id=meeting.id))
        rows = session.scalars(select(MeetingItemAllocation).filter_by(project_id=project.id, meeting_id=meeting.id)).all()
        needs = bool(minutes and (minutes.needs_regenerate or meeting.id in stale_meetings
                     or any(needs_resync(r, minutes) for r in rows)))
        if minutes and not needs and any(r.status == "superseded" for r in rows):
            # 新版正式事项已有人工归属（包括明确暂不归属）后，即可结束此次复核。
            decided = select(MeetingItemAllocation.minutes_item_id).where(
                MeetingItemAllocation.meeting_id == meeting.id, MeetingItemAllocation.confirmed_at.is_not(None),
                MeetingItemAllocation.status.in_(("confirmed", "unassigned")))
            needs = session.scalar(select(MinutesItem.id).where(MinutesItem.minutes_id == minutes.id,
                MinutesItem.deleted_at.is_(None), MinutesItem.confirmation_source != "unconfirmed",
                MinutesItem.item_type.in_(("action_item", "conclusion")), MinutesItem.id.not_in(decided)).limit(1)) is not None
        meetings.append(dict(id=meeting.id, title=meeting.title, meeting_date=meeting.meeting_date, meeting_hour=meeting.meeting_hour,
                             relation_source=link.relation_source, confirmed_at=link.confirmed_at, needs_resync=needs))
    return ProjectDetail(**ProjectOut.model_validate(project).model_dump(), meetings=meetings, stale_items=stale_items)


def soft_delete(db, pid):
    direct = MeetingItemAllocation.project_id == pid
    suggested = MeetingItemAllocation.suggestion["project_id"].as_integer() == pid
    affected = select(MeetingProject.meeting_id).where(MeetingProject.project_id == pid).union(
        select(MeetingItemAllocation.meeting_id).where(direct | suggested),
        select(MeetingDraftProject.meeting_id).where(MeetingDraftProject.project_id == pid),
    )
    while True:
        with db.write() as session:
            mids = set(session.scalars(affected))
            # 与归属确认、移除会议一致：先按主键升序锁会议，再锁项目。
            if mids:
                session.execute(select(Meeting.id).where(Meeting.id.in_(mids))
                                .order_by(Meeting.id).with_for_update()).all()
            project = project_row(session, pid, lock=True)
            current = set(session.scalars(affected))
            if not current <= mids:
                # 等锁期间有新会议完成关联。释放本轮锁，从会议开始重新按序获取。
                continue
            project.deleted = True
            if current:
                session.execute(delete(MeetingDraftProject).where(MeetingDraftProject.project_id == pid))
                allocations = update(MeetingItemAllocation).where(MeetingItemAllocation.meeting_id.in_(current))
                session.execute(allocations.where(direct).values(status="superseded"))
                session.execute(allocations.where(suggested).values(suggestion=None),
                                execution_options={"synchronize_session": False})
                session.execute(update(Meeting).where(Meeting.id.in_(current), Meeting.deleted.is_(False))
                                .values(allocation_revision=Meeting.allocation_revision + 1))
            session.flush()
            return ProjectOut.model_validate(project)
