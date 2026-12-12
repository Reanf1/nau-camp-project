"""失源提醒按会议与台账目标分组，每份会议贡献可独立保留或撤回。"""

from sqlalchemy import or_, select

from app.core.errors import AppError
from app.models import Meeting, MinutesItem
from app.models.projects import KeptStaleContribution, MeetingItemAllocation, Project, ProjectEvent
from app.schemas.projects import StaleProjectItem
from . import project_ledger as ledger


def groups(session, *, pid=None, mid=None):
    grouped = {}
    for kind, model in ledger.MODELS.items():
        target = getattr(ProjectEvent, kind + "_id")
        q = (
            select(ProjectEvent, model, Project.name, Meeting.title)
            .join_from(ProjectEvent, model, model.id == target)
            .join(Project, Project.id == ProjectEvent.project_id)
            .join(Meeting, Meeting.id == ProjectEvent.meeting_id)
            .join(MinutesItem, MinutesItem.id == ProjectEvent.source_minutes_item_id)
            .outerjoin(MeetingItemAllocation, MeetingItemAllocation.minutes_item_id == MinutesItem.id)
            .outerjoin(KeptStaleContribution, KeptStaleContribution.event_id == ProjectEvent.id)
            .where(
                ProjectEvent.active.is_(True),
                ProjectEvent.patch.is_not(None),
                ProjectEvent.source_kind == "meeting",
                Project.deleted.is_(False),
                Meeting.deleted.is_(False),
                model.deleted.is_(False),
                KeptStaleContribution.event_id.is_(None),
                or_(
                    MinutesItem.deleted_at.is_not(None),
                    ProjectEvent.source_item_type != MinutesItem.item_type,
                    MeetingItemAllocation.status == "superseded",
                ),
            )
            .order_by(ProjectEvent.id)
        )
        if pid is not None:
            q = q.where(Project.id == pid)
        if mid is not None:
            q = q.where(Meeting.id == mid)
        for event, entity, name, title in session.execute(q):
            key = kind, entity.id, event.meeting_id
            if key not in grouped:
                item = StaleProjectItem(
                    id=event.id,
                    event_ids=[],
                    project_id=event.project_id,
                    project_name=name,
                    entity_type=kind,
                    entity_id=entity.id,
                    code=ledger.code(kind, entity),
                    title=entity.title if kind == "task" else entity.current_value,
                    source_meeting_id=event.meeting_id,
                    source_meeting_title=title,
                    action_kind="updated",
                )
                grouped[key] = item, []
            item, events = grouped[key]
            events.append(event)
            item.event_ids.append(event.id)
            if event.action.startswith("create_"):
                item.action_kind = "created"
    return grouped


def list_for(session, **filters):
    return [item for item, _ in groups(session, **filters).values()]


def resolve(session, project, body):
    key = body.entity_type, body.entity_id, body.source_meeting_id
    group = groups(session, pid=project.id, mid=body.source_meeting_id).get(key)
    # 已锁定来源会议与项目。即使组首未变，增减任何一份贡献都要重新核对。
    if not group or sorted(body.expected_event_ids) != group[0].event_ids:
        raise AppError(409, 40903, "该条目已处理或来源已变化，请刷新")
    item, events = group
    entity = ledger.get_entity(session, project, body.entity_type, body.entity_id)
    before = ledger.values(body.entity_type, entity)
    if body.decision == "withdraw":
        affected = ledger.withdraw(session, project, events)
    else:
        session.add_all([KeptStaleContribution(event_id=e.id) for e in events])
        affected = []
    session.add(
        ProjectEvent(
            project_id=project.id,
            action=body.decision + "_stale_item",
            source_kind="manual",
            meeting_id=body.source_meeting_id,
            target_title=item.title,
            target_code=item.code,
            source_refs=[ref for e in events for ref in e.source_refs],
            before_snapshot=before,
            after_snapshot=ledger.values(body.entity_type, entity),
            affected_items=affected,
            **{body.entity_type + "_id": body.entity_id},
        )
    )
    project.state_revision += 1
    session.flush()
