"""项目差异比对占位、版本复查和分次审批。"""
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select

from app.core.errors import AppError
from app.db.base import utcnow
from app.models.projects import MeetingItemAllocation, MeetingProject, Project, ProjectFact, ProjectReview
from . import project_llm
from .allocation_service import current
from .meeting_service import meeting_row
from .project_changes import apply, clean_payload
from .project_store import (ENTITY, conflict, invalid, invalidate, project_row, refs_with_meetings, remember, replay,
                            review_out, snapshot, stale)


def inputs(session, project, meeting):
    minutes, items = current(session, meeting)
    linked = session.scalar(select(MeetingProject.id).filter_by(meeting_id=meeting.id, project_id=project.id,
                                                               relation_source="confirmed"))
    allocations = session.scalars(select(MeetingItemAllocation).filter_by(
        meeting_id=meeting.id, project_id=project.id, status="confirmed")).all()
    if allocations and all(a.target_action for a in allocations):
        raise AppError(409, 40903, "这些事项已写入项目，可在事项归属中直接修改")
    items = [items[a.minutes_item_id] for a in allocations if a.minutes_item_id in items and not a.target_action]
    if not linked or not items:
        raise AppError(422, 42215, "请先确认本项目的事项归属")
    context = {"items": [], "project_name": project.name}
    refs = {}
    for item in items:
        evidence = []
        for ref in refs_with_meetings(session, item.source_refs):
            eid = len(refs) + 1
            refs[eid] = ref
            evidence.append(dict(id=eid, quote=ref["quote"]))
        context["items"].append(dict(id=item.id, item_type=item.item_type, content=item.content, owner=item.owner,
                                     due_time_display=item.due_time_display, evidence=evidence))
    for kind, (entity, _, _) in ENTITY.items():
        context[kind + "s"] = [snapshot(e) for e in session.scalars(select(entity).filter_by(project_id=project.id, deleted=False))]
    return minutes, context, refs


def generate(db, config, pid, mid):
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True)
        project = project_row(session, pid, lock=True)
        minutes, context, refs = inputs(session, project, meeting)
        token = (minutes.revision_no, meeting.allocation_revision, project.state_revision)
        same = select(ProjectReview).filter_by(project_id=pid, meeting_id=mid, minutes_revision=token[0],
                                               allocation_revision=token[1])
        existing = session.scalar(same.where(ProjectReview.expected_state_revision == token[2],
            ProjectReview.status.in_(("pending", "partially_resolved", "resolved"))).order_by(ProjectReview.id.desc()).limit(1))
        if existing:
            return review_out(session, existing)
        review = session.scalar(same.where(ProjectReview.base_state_revision == token[2]))
        if review and review.status == "generating" and review.lease_expires_at > utcnow():
            raise AppError(409, 40902, "正在比对本项目")
        if not review:
            review = ProjectReview(project_id=pid, meeting_id=mid, minutes_id=minutes.id, minutes_revision=token[0],
                allocation_revision=token[1], base_state_revision=token[2], expected_state_revision=token[2])
            session.add(review)
        attempt = str(uuid4())
        review.status, review.attempt_id = "generating", attempt
        review.lease_expires_at = utcnow() + timedelta(seconds=config.llm_timeout_seconds + 5)
        session.flush()
        rid, minutes_id = review.id, minutes.id
    try:
        proposals = project_llm.compare(db, config, minutes_id, context)
        with db.write() as session:
            meeting = meeting_row(session, mid, lock=True)
            project = project_row(session, pid, lock=True)
            minutes, _ = current(session, meeting)
            review = session.get(ProjectReview, rid, with_for_update=True)
            if (review.attempt_id != attempt or review.status != "generating" or review.lease_expires_at <= utcnow()
                    or token != (minutes.revision_no, meeting.allocation_revision, project.state_revision)):
                raise stale()
            for kind, (_, model, _) in ENTITY.items():
                known = {e["id"]: e for e in context[kind + "s"]}
                for ordinal, proposal in enumerate(getattr(proposals, kind + "_changes"), 1):
                    target_field = "target_" + kind + "_id"
                    target = getattr(proposal, target_field)
                    payload = clean_payload(proposal.proposed_payload)
                    if kind == "fact" and (payload.get("fact_type") or known.get(target, {}).get("fact_type")) != "metric":
                        payload.pop("metric_key", None)
                    options = {target_field: target, "expected_" + kind + "_revision": known[target]["revision_no"] if target else None}
                    if kind == "fact":
                        options["proposed_metric_key"] = payload.get("metric_key")
                    session.add(model(project_id=pid, review_id=rid, ordinal=ordinal, change_type=proposal.change_type,
                        source_minutes_item_id=proposal.source_minutes_item_id, change_reason=proposal.change_reason,
                        proposed_payload=payload, source_refs=[refs[i] for i in dict.fromkeys(proposal.evidence_ids)],
                        candidates_json=[known[i] for i in dict.fromkeys(proposal.candidate_ids)],
                        needs_target_selection=bool(proposal.candidate_ids), **options))
            review.status = "pending" if proposals.task_changes or proposals.fact_changes else "resolved"
            review.attempt_id = review.lease_expires_at = None
            session.flush()
            return review_out(session, review)
    except Exception:
        with db.write() as session:
            review = session.get(ProjectReview, rid, with_for_update=True)
            if review.attempt_id == attempt:
                review.status, review.attempt_id, review.lease_expires_at = "failed", None, None
        raise


def resolve(db, rid, body):
    scope = f"project_resolve:{rid}"
    with db.read() as session:
        parent = session.execute(select(ProjectReview.meeting_id, ProjectReview.project_id).filter_by(id=rid)).first()
    if not parent:
        raise AppError(404, 40401, "批次不存在")
    mid, pid = parent
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True, include_deleted=True)
        project = session.get(Project, pid, with_for_update=True)
        digest, cached = replay(session, scope, body)
        if cached:
            return cached
        review = session.get(ProjectReview, rid, with_for_update=True)
        if project.deleted or meeting.deleted or review.status not in ("pending", "partially_resolved"):
            raise stale()
        minutes, _ = current(session, meeting)
        if (minutes.revision_no, meeting.allocation_revision, project.state_revision) != (
                review.minutes_revision, review.allocation_revision, review.expected_state_revision):
            raise stale()
        applied = False
        for kind, (entity, model, _) in ENTITY.items():
            rows = {c.id: c for c in session.scalars(select(model).filter_by(review_id=rid))}
            field = "target_" + kind + "_id"
            targets = {getattr(c, field) for c in rows.values() if c.status == "applied"}
            metric_keys = {c.after_snapshot.get("metric_key") for c in rows.values() if c.status == "applied"}
            for choice in getattr(body, kind + "_decisions"):
                change = rows.get(choice.change_id)
                if not change or change.status != "pending":
                    raise invalid("建议已处理或不属于该批次")
                requested = getattr(choice, field)
                if choice.decision != "apply_existing" and requested is not None:
                    raise invalid("只有应用到已有目标时才能指定编号")
                if choice.decision == "reject":
                    change.status, change.resolve_request_id, change.resolved_at = "rejected", body.request_id, utcnow()
                    continue
                payload = dict(change.proposed_payload)
                if choice.payload_override:
                    payload.update(clean_payload(choice.payload_override))
                fixed = getattr(change, field)
                candidates = {e["id"]: e["revision_no"] for e in change.candidates_json}
                target, new = None, choice.decision == "create_new"
                if new:
                    if change.change_type != "create" and not candidates:
                        raise invalid("该建议须应用到已有目标")
                else:
                    tid = requested or fixed
                    if tid is None or (tid != fixed and tid not in candidates):
                        raise invalid("请选择建议中的目标")
                    if tid in targets:
                        raise conflict()
                    target = session.get(entity, tid)
                    revision = candidates.get(tid) if tid in candidates else getattr(change, "expected_" + kind + "_revision")
                    if not target or target.deleted or target.project_id != pid or target.revision_no != revision:
                        raise stale()
                if kind == "fact":
                    key = payload.get("metric_key") or (target.metric_key if target else None)
                    if key:
                        if key in metric_keys:
                            raise conflict()
                        metric_keys.add(key)
                        previous = session.scalar(select(ProjectFact).filter_by(project_id=pid, metric_key=key))
                        if new and previous:
                            if previous.status != "archived" or previous.id in targets:
                                raise conflict()
                            target, new, change.change_type = previous, False, "restore"
                target = apply(session, project, kind, change, target, payload, body.request_id, mid, new=new)
                targets.add(target.id)
                applied = True
        if applied:
            project.state_revision += 1
            review.expected_state_revision = project.state_revision
            invalidate(session, project_id=pid, except_review=rid)
        pending = any(session.scalar(select(model.id).filter_by(review_id=rid, status="pending").limit(1))
                      for _, model, _ in ENTITY.values())
        review.status = "partially_resolved" if pending else "resolved"
        session.flush()
        return remember(session, scope, body, digest, review_out(session, review))
