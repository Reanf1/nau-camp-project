"""撤回指定会议对项目的贡献，按剩余历史重建当前状态。调用方持有会议锁。"""
from datetime import date

from sqlalchemy import delete, select

from app.models import Meeting, Minutes, MinutesItem
from app.models.projects import MeetingProject, Project, ProjectFact, ProjectReview, ProjectTask
from .project_store import ENTITY, invalidate, soft_delete, stale, supersede, sync_task


def remove_meeting(session, meeting):
    mid = meeting.id
    supersede(session, mid)
    meeting.allocation_revision += 1
    invalidate(session, meeting_id=mid)
    review_ids = session.scalars(select(ProjectReview.id).filter_by(meeting_id=mid)).all()
    items = set(session.scalars(select(MinutesItem.id).join(Minutes).where(Minutes.meeting_id == mid)))
    affected = set(session.scalars(select(MeetingProject.project_id).filter_by(meeting_id=mid)))
    entities = {}
    for kind, (model, change, _) in ENTITY.items():
        target = getattr(change, "target_" + kind + "_id")
        ids = set(session.scalars(select(target).where(change.review_id.in_(review_ids), change.status == "applied")))
        ids.update(session.scalars(select(model.id).where(model.origin_minutes_item_id.in_(items))))
        entities[kind] = ids
        affected.update(session.scalars(select(model.project_id).where(model.id.in_(ids))))
    projects = session.scalars(select(Project).where(Project.id.in_(affected)).order_by(Project.id).with_for_update()).all()
    changed = set()
    for kind, ids in entities.items():
        entity_model, model, _ = ENTITY[kind]
        target = getattr(model, "target_" + kind + "_id")
        for entity in session.scalars(select(entity_model).where(entity_model.id.in_(ids))):
            if entity.project_id not in affected:
                raise stale()
            changed.add(entity.project_id)
            timeline = session.scalars(select(model).where(target == entity.id, model.status == "applied")
                                       .order_by(model.resolved_at, model.id)).all()
            keep = [c for c in timeline if c.review_id not in review_ids]
            surviving = [c for c in keep if c.change_type not in ("migrated_in", "migrated_out")]
            if not surviving:
                # 先释放所有变更和待审目标外键，再删除仅由被删会议产生的实体。
                session.execute(delete(model).where(target == entity.id))
                session.flush()
                session.delete(entity)
                continue
            state = None
            # 跳过撤回的步骤，只重放其余步骤实际修改的字段，避免恢复已删除会议的中间值。
            for c in keep:
                before, after = c.before_snapshot or {}, dict(c.after_snapshot)
                if state is None:
                    state = dict(after)
                else:
                    state.update({k: v for k, v in after.items() if before.get(k) != v})
                # 已发布的快照与引文保留原样；只重建清单中的当前值。
                if state.get("last_source_meeting_id") == mid:
                    state["last_source_meeting_id"] = (session.get(ProjectReview, c.review_id).meeting_id
                                                        if c.review_id else None)
            for c in timeline:
                if c.review_id in review_ids:
                    c.status = "withdrawn"
            # 版本只能向前走；保留实体的现项目和编号（人工迁移本身不依赖被删会议）。
            for field, value in state.items():
                if field not in ("id", "project_id", "task_code", "fact_code", "revision_no"):
                    if field == "due_date" and value:
                        value = date.fromisoformat(value)
                    setattr(entity, field, value)
            entity.revision_no += 1
            if kind == "task":
                sync_task(session, entity)
    session.flush()
    for project in projects:
        if project.id in changed:
            project.state_revision += 1
            invalidate(session, project_id=project.id)
        live = session.scalar(select(Meeting.id).join(MeetingProject).where(
            MeetingProject.project_id == project.id, Meeting.deleted.is_(False)).limit(1))
        manual = any(session.scalar(select(model.id).where(model.project_id == project.id,
                     model.origin_minutes_item_id.is_(None)).limit(1)) for model in (ProjectTask, ProjectFact))
        if not live and not manual and not project.deleted:
            soft_delete(session, project)
