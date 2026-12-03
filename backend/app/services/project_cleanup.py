"""按项目撤回会议贡献。与解除关联和 T1 软删除共用同一事务。"""

from sqlalchemy import delete, select, update

from app.models.projects import MeetingItemAllocation, MeetingProject, Project, ProjectEvent
from . import project_ledger as ledger
from .project_store import invalidate


def unlink(session, project, meeting, action):
    events = session.scalars(
        ledger.contribution_query(project.id).where(
            ProjectEvent.meeting_id == meeting.id, ProjectEvent.source_kind == "meeting"
        )
    ).all()
    affected = ledger.withdraw(session, project, events)
    session.execute(
        update(MeetingItemAllocation)
        .where(MeetingItemAllocation.meeting_id == meeting.id, MeetingItemAllocation.project_id == project.id)
        .values(status="superseded")
    )
    session.execute(delete(MeetingProject).filter_by(meeting_id=meeting.id, project_id=project.id))
    ledger.meeting_event(session, project, meeting, action, "manual", affected)
    project.state_revision += 1
    invalidate(session, project_id=project.id)
    return affected


def remove_meeting(session, meeting):
    links = select(MeetingProject.project_id).filter_by(meeting_id=meeting.id)
    events = select(ProjectEvent.project_id).filter_by(
        meeting_id=meeting.id, source_kind="meeting", active=True
    )
    ids = links.union(events.where(ProjectEvent.patch.is_not(None)))
    for project in session.scalars(
        select(Project).where(Project.id.in_(ids)).order_by(Project.id).with_for_update()
    ):
        unlink(session, project, meeting, "delete_meeting")
    meeting.allocation_revision += 1
    invalidate(session, meeting_id=meeting.id)
