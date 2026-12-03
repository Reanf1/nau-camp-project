"""在会议的业务时间轴上逐字段还原台账，不读取项目当前清单。"""

from sqlalchemy import func, select, tuple_

from app.models import Meeting
from app.models.projects import MeetingDraftProject, MeetingProject, Project, ProjectEvent
from app.schemas.api import LinkedProjectSummary
from app.schemas.projects import ProjectProgress
from . import project_ledger as ledger
from .project_store import invalid


def get(session, meeting, selected):
    links = [
        LinkedProjectSummary(id=p.id, name=p.name, relation_source=link.relation_source)
        for p, link in session.execute(
            select(Project, MeetingProject)
            .join(MeetingProject)
            .where(
                MeetingProject.meeting_id == meeting.id,
                MeetingProject.relation_source == "confirmed",
                Project.deleted.is_(False),
            )
            .order_by(Project.id)
        )
    ]
    if selected is not None and selected not in {p.id for p in links}:
        raise invalid("请选择本场会议已关联的项目")
    pid = selected if selected is not None else links[0].id if links else None
    before = dict(prior_meetings=[], tasks=[], conclusions=[])
    current = dict(
        project_created_in_meeting=False, meeting_linked=pid is not None, task_changes=[], conclusion_changes=[]
    )
    if pid is not None:
        end = (meeting.meeting_date, meeting.meeting_hour, meeting.id)
        key = tuple_(Meeting.meeting_date, Meeting.meeting_hour, Meeting.id)
        members = (
            select(Meeting, MeetingProject)
            .join(MeetingProject)
            .where(
                MeetingProject.project_id == pid,
                MeetingProject.relation_source == "confirmed",
                Meeting.deleted.is_(False),
            )
        )
        for row, link in session.execute(members.where(key < end).order_by(*key.clauses)):
            before["prior_meetings"].append(ledger.meeting_summary(row, link))
        current["project_created_in_meeting"] = (
            session.scalar(
                select(MeetingDraftProject.id).filter_by(project_id=pid, meeting_id=meeting.id).limit(1)
            )
            is not None
        )
        events = (
            ledger.contribution_query(pid)
            .join(Meeting, Meeting.id == ProjectEvent.meeting_id)
            .where(ProjectEvent.source_kind == "meeting", Meeting.deleted.is_(False), key <= end)
            .order_by(*key.clauses, func.coalesce(ProjectEvent.sequence_no, ProjectEvent.id), ProjectEvent.id)
        )
        states, steps = {}, {}
        for event in session.scalars(events):
            kind = "task" if event.task_id else "conclusion"
            eid = getattr(event, kind + "_id")
            ident = kind, eid
            previous = states.get(ident)
            state = ledger.fold(previous, event, kind)
            # 此处的前后对比也来自截断视图，避免泄露手动修改或未来会议字段。
            step = ledger.event_out(session, event)
            state.pop("legacy_status", None)
            step.before_snapshot, step.after_snapshot = previous, state
            step.target_title = state["title" if kind == "task" else "content"]
            states[ident] = state
            if event.meeting_id == meeting.id:
                current[kind + "_changes"].append(step)
            else:
                steps.setdefault(ident, []).append(step)
        for (kind, eid), trail in steps.items():
            snapshot = dict(trail[-1].after_snapshot)
            if snapshot.pop("deleted", False):
                continue
            before[kind + "s"].append(
                {**snapshot, "id": eid, kind + "_code": trail[-1].target_code, "steps": trail}
            )
        before["tasks"].sort(key=lambda t: (ledger.TASK_ORDER[t["status"]], t["id"]))
        before["conclusions"].sort(key=lambda c: c["id"])
    return ProjectProgress(
        linked_projects=links, selected_project_id=pid, before_meeting=before, current_meeting_changes=current
    )
