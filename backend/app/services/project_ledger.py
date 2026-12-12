"""项目台账及其事件。当前清单保存可编辑状态，会议进度只重放会议贡献。"""

from datetime import date

from sqlalchemy import case, func, select

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import Meeting
from app.models.projects import (
    MeetingProject,
    ProjectEvent,
    ProjectFact,
    ProjectTask,
)
from app.schemas.projects import ConclusionOut, EventOut, ProjectMeeting, TaskOut, TaskPayload
from .project_store import invalid, refs_with_meetings

TASK_ORDER = {"in_progress": 0, "done": 1, "todo": 2, "cancelled": 3}
MODELS = {"task": ProjectTask, "conclusion": ProjectFact}
TASK_FIELDS = tuple(TaskPayload.model_fields)


def code(kind, entity):
    if kind == "task":
        return entity.task_code
    return "C-" + entity.fact_code.split("-", 1)[-1]


def normalize_task(state):
    # 撤回创建来源后，后续事件可能只重申了明确状态，没有提供对应值。
    if not state.get("owner") and state.get("owner_status") == "explicit":
        state["owner_status"] = "unmentioned"
    if not state.get("due_date") and not state.get("due_date_raw") and state.get("due_date_status") == "explicit":
        state["due_date_status"] = "unmentioned"
    return state


def values(kind, entity):
    if kind == "conclusion":
        return {"content": entity.current_value, "note": entity.conflict_notes, "deleted": entity.deleted}
    result = {field: getattr(entity, field) for field in TASK_FIELDS}
    result["due_date"] = entity.due_date.isoformat() if entity.due_date else None
    return normalize_task({**result, "deleted": entity.deleted})


def empty_state(kind, label):
    if kind == "conclusion":
        return dict(content=label, note=None, deleted=False)
    return {
        **dict.fromkeys(TASK_FIELDS),
        "title": label[:255],
        "status": "todo",
        "owner_status": "unmentioned",
        "due_date_status": "unmentioned",
        "deleted": False,
    }


def assign_fields(kind, entity, patch):
    for field, value in patch.items():
        if kind == "conclusion" and field == "content":
            entity.current_value, entity.title = value, value[:255]
        elif kind == "conclusion" and field == "note":
            entity.conflict_notes = value
        elif kind == "conclusion" and field == "legacy_status":
            entity.status = value
        else:
            if field == "due_date" and isinstance(value, str):
                value = date.fromisoformat(value)
            setattr(entity, field, value)


def task_patch(payload, base):
    patch = dict(payload)
    for field in ("title", "status", "owner_status", "due_date_status"):
        if field in patch and patch[field] is None:
            raise invalid(f"{field} 不能为空")
    for field in ("owner", "due_date"):
        presence = field + "_status"
        if field in patch:
            patch.setdefault(presence, "explicit" if patch[field] else "unmentioned")
        if patch.get(presence) in ("unmentioned", "tbd"):
            patch[field] = None
        elif patch.get(presence) == "explicit" and not patch.get(field, base.get(field)):
            raise invalid("请填写明确的负责人或日期")
    if "due_time_display" not in patch:
        if "due_date" in patch:
            patch["due_time_display"] = patch["due_date"] or patch.get("due_date_raw")
        elif "due_date_raw" in patch:
            patch["due_time_display"] = patch["due_date_raw"]
    return patch


def item_source(session, item):
    """台账写入和归属撤回使用同一份会议事项出处。"""
    return dict(
        source_minutes_item_id=item.id if item else None,
        source_content=item.content if item else None,
        source_item_type=item.item_type if item else None,
        source_refs=refs_with_meetings(session, item.source_refs) if item else [],
    )


def _new_entity(project, kind):
    if kind == "task":
        project.task_sequence += 1
        return ProjectTask(project_id=project.id, task_code=f"T-{project.task_sequence:03d}")
    project.fact_sequence += 1
    return ProjectFact(project_id=project.id, fact_code=f"C-{project.fact_sequence:03d}", fact_type="arrangement")


def write(session, project, kind, entity, payload, *, meeting=None, item=None, deleting=False, origin=False):
    new = entity is None
    previous = None if new else values(kind, entity)
    if deleting:
        patch = {"deleted": True}
    elif kind == "task":
        patch = task_patch(payload, previous or {})
    else:
        patch = dict(payload)
        if "content" in patch and not patch["content"]:
            raise invalid("结论内容不能为空")
    if new:
        label = patch.get("title" if kind == "task" else "content")
        if not label:
            raise invalid("请填写任务标题或结论内容")
        patch = {**empty_state(kind, label), **patch}
        entity = _new_entity(project, kind)
        session.add(entity)
    else:
        # 会议可再次确认同一条目，仅记录本场事项与出处。
        if not patch and (meeting is None or item is None):
            raise invalid("请填写要修改的字段")
        entity.revision_no += 1
    if item and (new or origin):
        entity.origin_minutes_item_id = item.id
    assign_fields(kind, entity, patch)
    if meeting:
        entity.last_source_meeting_id = meeting.id
    session.flush()
    after = values(kind, entity)
    action = "create" if new or origin else "update"
    if deleting:
        action = "delete"
    event = ProjectEvent(
        project_id=project.id,
        action=f"{action}_{kind}",
        source_kind="meeting" if meeting else "manual",
        meeting_id=meeting.id if meeting else None,
        **item_source(session, item),
        target_code=code(kind, entity),
        target_title=after.get("title", after.get("content")),
        before_snapshot=previous,
        after_snapshot=after,
        patch=patch,
        **{kind + "_id": entity.id},
    )
    session.add(event)
    return entity, event


def get_entity(session, project, kind, eid, *, allow_deleted=False):
    entity = session.get(MODELS[kind], eid) if eid is not None else None
    if not entity or entity.project_id != project.id or (entity.deleted and not allow_deleted):
        raise AppError(404, 40401, "该项目中找不到对应条目")
    return entity


def _entity_outputs(session, kind, query):
    model = MODELS[kind]
    # 与撤回重建使用同一贡献顺序。人工修改也是贡献，不能跳过它去取较早的会议引文。
    latest = (
        contribution_query(model.project_id)
        .with_only_columns(ProjectEvent.id)
        .where(getattr(ProjectEvent, kind + "_id") == model.id)
        .order_by(func.coalesce(ProjectEvent.sequence_no, ProjectEvent.id).desc(), ProjectEvent.id.desc())
        .correlate(model)
        .limit(1)
        .scalar_subquery()
    )
    query = (
        query.add_columns(
            Meeting.title, Meeting.deleted, ProjectEvent.source_minutes_item_id, ProjectEvent.source_refs
        )
        .outerjoin(Meeting, Meeting.id == model.last_source_meeting_id)
        .outerjoin(
            ProjectEvent,
            (ProjectEvent.id == latest)
            & (ProjectEvent.source_kind == "meeting")
            & (ProjectEvent.meeting_id == Meeting.id)
            & Meeting.deleted.is_(False),
        )
    )
    for entity, title, deleted, item_id, refs in session.execute(query):
        refs = refs or []
        if any(ref.get("meeting_id") is None for ref in refs):
            refs = refs_with_meetings(session, refs)
        common = dict(
            id=entity.id,
            project_id=entity.project_id,
            **values(kind, entity),
            revision_no=entity.revision_no,
            created_at=entity.created_at,
            updated_at=entity.updated_at,
            last_source_meeting_id=entity.last_source_meeting_id,
            last_source_meeting_title=title,
            last_source_meeting_deleted=bool(deleted),
            last_source_minutes_item_id=item_id,
            last_source_refs=refs,
        )
        if kind == "task":
            yield TaskOut(
                **common, task_code=entity.task_code, origin_minutes_item_id=entity.origin_minutes_item_id
            )
        else:
            yield ConclusionOut(**common, conclusion_code=code(kind, entity))


def public(session, kind, entity):
    return next(_entity_outputs(session, kind, select(MODELS[kind]).filter_by(id=entity.id)))


def list_entities(session, pid, kind):
    model = MODELS[kind]
    q = select(model).filter_by(project_id=pid, deleted=False)
    if kind == "task":
        q = q.order_by(case(TASK_ORDER, value=model.status, else_=4))
    return list(_entity_outputs(session, kind, q.order_by(model.id)))


def event_out(session, event):
    meeting = session.get(Meeting, event.meeting_id) if event.meeting_id else None
    kind = (
        "task" if event.task_id is not None else "conclusion" if event.conclusion_id is not None else "meeting"
    )
    before, after = event.before_snapshot, event.after_snapshot
    if kind == "task":
        # 历史 JSON 只在读取时纠正，不回写原始事件。
        before = normalize_task(dict(before)) if before else None
        after = normalize_task(dict(after)) if after else None
    return EventOut(
        id=event.id,
        project_id=event.project_id,
        action=event.action,
        created_at=event.created_at,
        source_kind=event.source_kind,
        target_type=kind,
        target_id=getattr(event, kind + "_id"),
        target_code=event.target_code,
        target_title=event.target_title,
        meeting_id=event.meeting_id,
        meeting_title=meeting.title if meeting else None,
        meeting_deleted=bool(meeting and meeting.deleted),
        meeting_datetime=f"{meeting.meeting_date}T{meeting.meeting_hour}" if meeting else None,
        source_minutes_item_id=event.source_minutes_item_id,
        source_item_type=event.source_item_type,
        source_refs=refs_with_meetings(session, event.source_refs),
        before_snapshot=before,
        after_snapshot=after,
        affected_items=event.affected_items,
        active=event.active,
    )


def history(session, pid, kind=None, eid=None):
    q = select(ProjectEvent).filter_by(project_id=pid)
    if kind:
        q = q.where(
            (getattr(ProjectEvent, kind + "_id") == eid)
            | ProjectEvent.action.in_(("remove_meeting", "delete_meeting"))
        )
    else:
        q = q.where(ProjectEvent.active.is_(True))
    result = []
    for event in session.scalars(q.order_by(ProjectEvent.created_at.desc(), ProjectEvent.id.desc())):
        if not kind or event.action not in ("remove_meeting", "delete_meeting"):
            result.append(event_out(session, event))
            continue
        # 单条任务或结论的历史只展开本次撤回中属于它的明细。
        for detail in event.affected_items:
            if detail["id"] != eid or detail["entity_type"] != kind:
                continue
            target = dict(
                target_type=kind, target_id=eid,
                target_title=detail["title"], target_code=detail["code"],
                before_snapshot=detail["before_snapshot"], after_snapshot=detail["after_snapshot"],
            )
            result.append(event_out(session, event).model_copy(update=target))
            break
    return result


def link(session, project, meeting, source):
    row = session.scalar(select(MeetingProject).filter_by(project_id=project.id, meeting_id=meeting.id))
    if row and row.relation_source == "confirmed":
        return False
    if not row:
        row = MeetingProject(project_id=project.id, meeting_id=meeting.id)
        session.add(row)
    row.relation_source, row.confirmed_at = "confirmed", utcnow()
    meeting_event(session, project, meeting, "add_meeting", source)
    return True


def meeting_event(session, project, meeting, action, source, affected=None):
    info = {
        "id": meeting.id,
        "title": meeting.title,
        "meeting_datetime": f"{meeting.meeting_date}T{meeting.meeting_hour}",
    }
    session.add(
        ProjectEvent(
            project_id=project.id,
            action=action,
            source_kind=source,
            meeting_id=meeting.id,
            target_title=meeting.title,
            before_snapshot=None if action == "add_meeting" else info,
            after_snapshot=info if action == "add_meeting" else None,
            affected_items=affected or [],
        )
    )


def contribution_query(pid):
    return select(ProjectEvent).where(
        ProjectEvent.project_id == pid, ProjectEvent.active.is_(True), ProjectEvent.patch.is_not(None)
    )


def fold(state, event, kind):
    # 创建事件被撤回后，首个存活更新沿用当时的目标名称。来源事项可能只描述进展。
    if not state:
        state = empty_state(kind, event.target_title or event.source_content)
    result = {**state, **event.patch}
    return normalize_task(result) if kind == "task" else result


def withdraw(session, project, events):
    """整组撤回后，每个目标只重建一次；返回供父历史记录展开的处置明细。"""
    targets = {}
    for event in events:
        kind = "task" if event.task_id else "conclusion"
        eid = getattr(event, kind + "_id")
        targets.setdefault((kind, eid), set()).add(event.source_minutes_item_id)
        event.active = False
    session.flush()
    result = []
    for (kind, eid), sources in targets.items():
        entity = get_entity(session, project, kind, eid, allow_deleted=True)
        before = values(kind, entity)
        rebuild(session, project.id, kind, entity)
        if entity.origin_minutes_item_id in sources:
            entity.origin_minutes_item_id = None
        entity.revision_no += 1
        result.append(
            dict(
                id=eid,
                entity_type=kind,
                code=code(kind, entity),
                title=entity.title if kind == "task" else entity.current_value,
                before_snapshot=before,
                after_snapshot=values(kind, entity),
                disposition="deleted" if entity.deleted else "reverted",
            )
        )
    return result


def meeting_summary(meeting, link):
    return ProjectMeeting(
        id=meeting.id,
        title=meeting.title,
        meeting_date=meeting.meeting_date,
        meeting_hour=meeting.meeting_hour,
        relation_source=link.relation_source,
        confirmed_at=link.confirmed_at,
    )


def rebuild(session, pid, kind, entity):
    attr = getattr(ProjectEvent, kind + "_id")
    q = (
        contribution_query(pid)
        .where(attr == entity.id)
        .order_by(func.coalesce(ProjectEvent.sequence_no, ProjectEvent.id), ProjectEvent.id)
    )
    state, last_mid = None, None
    for event in session.scalars(q):
        state = fold(state, event, kind)
        if event.source_kind == "meeting":
            last_mid = event.meeting_id
    if state is None:
        entity.deleted = True
    else:
        if kind == "conclusion":
            entity.status = state.pop("legacy_status", "active")
        assign_fields(kind, entity, state)
    entity.last_source_meeting_id = last_mid
