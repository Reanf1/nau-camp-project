"""确认归属与写入台账共享一个事务。每个正式事项最多保留一个当前目标。"""

from uuid import uuid4

from sqlalchemy import delete, select

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import MeetingDocument, MinutesItem
from app.models.projects import (
    MeetingSuggestionLease,
    MeetingDraftProject,
    MeetingItemAllocation,
    MeetingProject,
    Project,
    ProjectEvent,
)
from app.schemas.projects import AllocationsOut
from . import llm_client, project_ledger as ledger, project_llm, stale_items
from .background import new_task
from .meeting_service import audit, meeting_row, minutes_row
from .project_store import check_project_names, invalid, project_row, refs_with_meetings, remember, replay, stale


def current(session, meeting):
    minutes = minutes_row(session, meeting.id)
    if not minutes or minutes.status != "saved" or minutes.needs_regenerate:
        raise stale()
    items = session.scalars(
        select(MinutesItem)
        .where(
            MinutesItem.minutes_id == minutes.id,
            MinutesItem.deleted_at.is_(None),
            MinutesItem.confirmation_source != "unconfirmed",
            MinutesItem.item_type.in_(("conclusion", "action_item")),
        )
        .order_by(MinutesItem.id)
    ).all()
    return minutes, {i.id: i for i in items}


def entries(session, mid):
    return {
        a.minutes_item_id: a for a in session.scalars(select(MeetingItemAllocation).filter_by(meeting_id=mid))
    }


def task_defaults(item):
    return dict(
        status={"open": "todo", "done": "done", "in_progress": "in_progress", "cancelled": "cancelled"}.get(
            item.status, "todo"
        ),
        owner=item.owner,
        owner_status=item.owner_status,
        due_date=item.due_date.isoformat() if item.due_date else None,
        due_date_status=item.due_date_status,
        due_date_raw=item.due_date_raw,
        due_time_display=item.due_time_display,
    )


def output(session, meeting, *, fresh_suggestions=None):
    minutes, items = current(session, meeting)
    allocation = entries(session, meeting.id)
    rows = []
    for iid, item in items.items():
        row = allocation.get(iid)
        if row and row.status == "superseded":
            row = None
        status = row.status if row else "unassigned"
        tid, cid = (row.target_task_id, row.target_conclusion_id) if row else (None, None)
        kind = "task" if tid else "conclusion"
        applied = (
            session.get(ledger.MODELS[kind], tid or cid) if status == "confirmed" and (tid or cid) else None
        )
        if applied and applied.deleted:
            applied = None
        rows.append(
            dict(
                **{k: v for k, v in task_defaults(item).items() if k != "status"},
                minutes_item_id=iid,
                item_type=item.item_type,
                content=item.content,
                item_status=item.status,
                status=status,
                suggestion=row.suggestion if status == "suggested" else None,
                applied_project_id=row.project_id if applied else None,
                allocation_status=status,
                confirmed_at=row.confirmed_at if row else None,
                source_refs=refs_with_meetings(session, item.source_refs),
                project_id=row.project_id if row else None,
                proposed_new_project_name=row.proposed_new_project_name if row else None,
                draft_key=row.draft_key if row else None,
                target_action=row.target_action if row else None,
                target_task_id=tid,
                target_conclusion_id=cid,
                proposed_payload=(row.proposed_payload or {}) if row else {},
                applied_task_id=tid if applied else None,
                applied_conclusion_id=cid if applied else None,
                applied_payload=ledger.values(kind, applied) if applied else None,
            )
        )
        if fresh_suggestions is not None:
            # 只有主动请求建议的响应才可覆盖本次展示。GET 始终回显用户的确认结果。
            fresh = fresh_suggestions[iid]
            rows[-1].update(fresh, suggestion=fresh)
    return AllocationsOut(
        meeting_id=meeting.id,
        allocation_revision=meeting.allocation_revision,
        minutes_revision=minutes.revision_no,
        allocations=rows, stale_items=stale_items.list_for(session, mid=meeting.id),
    )


def suggest(db, config, mid, queue=None):
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True)
        if session.get(MeetingSuggestionLease, mid):
            raise AppError(409, 40902, "正在识别本场会议的归属建议")
        minutes, items = current(session, meeting)
        title = "识别归属建议 · " + meeting.title
        if not items:
            result = output(session, meeting)
            return new_task(session, "allocation_suggest", title, mid=mid, result=result) if queue else result
        if queue:
            llm_client.require_available(config)
        token, rid = (minutes.revision_no, meeting.allocation_revision), minutes.id
        projects = []
        for p in session.scalars(select(Project).filter_by(deleted=False).order_by(Project.id)):
            brief = dict(id=p.id, name=p.name, description=p.description)
            for kind, model in ledger.MODELS.items():
                brief[kind + "s"] = [
                    dict(id=e.id, code=ledger.code(kind, e), **ledger.values(kind, e))
                    for e in session.scalars(
                        select(model).filter_by(project_id=p.id, deleted=False).order_by(model.id)
                    )
                ]
            projects.append(brief)
        context = dict(
            title=meeting.title,
            transcript=session.scalar(select(MeetingDocument.normalized_text).filter_by(active_meeting_id=mid)) or "",
            items=[
                dict(
                    id=i.id,
                    content=i.content,
                    item_type=i.item_type,
                    quotes=[r["quote"] for r in i.source_refs],
                    task_defaults=task_defaults(i),
                )
                for i in items.values()
            ],
            projects=projects,
            linked_project_ids=session.scalars(
                select(MeetingProject.project_id)
                .join(Project)
                .where(
                    MeetingProject.meeting_id == mid,
                    Project.deleted.is_(False),
                    MeetingProject.relation_source == "confirmed",
                )
            ).all(),
        )
        attempt = uuid4().hex
        session.add(MeetingSuggestionLease(meeting_id=mid, attempt_id=attempt))
        task = new_task(session, "allocation_suggest", title, mid=mid, attempt=attempt) if queue else None

    def work():
        try:
            return finish_suggestion(db, config, mid, rid, token, context, attempt)
        finally:
            with db.write() as session:
                session.execute(delete(MeetingSuggestionLease).filter_by(meeting_id=mid, attempt_id=attempt))

    return queue.dispatch(task, work) if queue else work()


def finish_suggestion(db, config, mid, rid, token, context, attempt):
    suggestions = project_llm.suggest(db, config, rid, context)
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True)
        lease = session.get(MeetingSuggestionLease, mid)
        if not lease or lease.attempt_id != attempt:
            raise stale()
        minutes, _ = current(session, meeting)
        if (minutes.revision_no, meeting.allocation_revision) != token:
            raise stale()
        allocation = entries(session, mid)
        targets = {
            pid: project_row(session, pid, lock=True)
            for pid in sorted({rec.project_id for rec in suggestions.allocations if rec.project_id is not None})
        }
        fresh = {}
        for rec in suggestions.allocations:
            if rec.project_id is not None:
                p = targets[rec.project_id]
                if rec.target_task_id or rec.target_conclusion_id:
                    ledger.get_entity(
                        session,
                        p,
                        "task" if rec.target_task_id else "conclusion",
                        rec.target_task_id or rec.target_conclusion_id,
                    )
            row = allocation.get(rec.minutes_item_id) or MeetingItemAllocation(
                meeting_id=mid, minutes_item_id=rec.minutes_item_id
            )
            fresh[rec.minutes_item_id] = rec.model_dump(exclude={"minutes_item_id"})
            if row.status == "confirmed":
                row.suggestion = None
            else:
                has_target = rec.project_id is not None or rec.draft_key is not None
                row.suggestion = fresh[rec.minutes_item_id] if has_target else None
                for key, value in fresh[rec.minutes_item_id].items():
                    setattr(row, key, value)
                row.status = "suggested" if has_target else "unassigned"
            session.add(row)
        return output(session, meeting, fresh_suggestions=fresh)


def live_draft_project(session, mid, key):
    match = session.execute(select(MeetingDraftProject, Project.deleted).outerjoin(Project).where(
        MeetingDraftProject.meeting_id == mid, MeetingDraftProject.draft_key == key)).one_or_none()
    if match:
        mapping, deleted = match
        if deleted is False:
            return mapping.project_id
        # 兼容旧库中失效的映射。新项目取得 ID 时会一并释放草稿唯一键。
        session.delete(mapping)
    return None


def destinations(session, mid, choices, drafts):
    if drafts:
        reused = [d.name for key, d in drafts.items() if live_draft_project(session, mid, key) is not None]
        check_project_names(session, [d.name for d in drafts.values()], reused=reused)

    resolved = {}
    for key in dict.fromkeys(c.draft_key for c in choices if c.decision == "assign_new"):
        pid = live_draft_project(session, mid, key)
        if pid is None:
            draft = drafts.get(key)
            if not draft:
                raise invalid("请提供新建项目的名称及建议编号")
            project = Project(name=draft.name, description=draft.description)
            session.add(project)
            session.flush()
            pid = project.id
            session.add(MeetingDraftProject(meeting_id=mid, draft_key=key, project_id=pid))
        resolved[key] = pid
    return [resolved[c.draft_key] if c.decision == "assign_new" else c.project_id for c in choices]


def apply_choice(session, meeting, item, row, choice, project, previous, projects):
    action = choice.target_action
    if project is None:
        if any(
            (
                action,
                choice.target_task_id,
                choice.target_conclusion_id,
                choice.task_payload,
                choice.conclusion_payload,
            )
        ):
            raise invalid("暂不归属时请清空目标与修改字段")
    else:
        action = action or ("create_task" if item.item_type == "action_item" else "create_conclusion")
        try:
            project_llm.check_target(item.item_type, action, choice.target_task_id, choice.target_conclusion_id)
        except ValueError as exc:
            raise invalid(str(exc)) from exc
    kind = action.split("_")[1] if action else None
    target_id = choice.target_task_id or choice.target_conclusion_id
    old = None
    if project:
        for event in reversed(previous):
            eid = getattr(event, kind + "_id")
            if event.project_id != project.id or not eid:
                continue
            same_creation = action.startswith("create_") and event.action == action
            if eid == target_id or (same_creation and not session.get(ledger.MODELS[kind], eid).deleted):
                old = event
                break
    # 升级前一个事项可能产生多个旧审批记录；仅保留本次选择的目标，其余贡献全部撤回。
    for pid in sorted({e.project_id for e in previous if e is not old}):
        p = projects[pid]
        removed = [e for e in previous if e.project_id == pid and e is not old]
        for detail in ledger.withdraw(session, p, removed):
            k, eid = detail["entity_type"], detail["id"]
            session.add(
                ProjectEvent(
                    project_id=pid,
                    action=("delete_" if detail["disposition"] == "deleted" else "update_") + k,
                    source_kind="meeting",
                    meeting_id=meeting.id,
                    source_minutes_item_id=item.id,
                    source_item_type=item.item_type,
                    source_content=item.content,
                    source_refs=refs_with_meetings(session, item.source_refs),
                    target_code=detail["code"],
                    target_title=detail["title"],
                    before_snapshot=detail["before_snapshot"],
                    after_snapshot=detail["after_snapshot"],
                    **{k + "_id": eid},
                )
            )
    row.project_id, row.draft_key, row.status = (
        (project.id if project else None),
        choice.draft_key,
        ("confirmed" if project else "unassigned"),
    )
    row.suggestion = row.proposed_new_project_name = None
    row.confirmed_at, row.target_action, row.target_task_id, row.target_conclusion_id = (
        utcnow(),
        action,
        None,
        None,
    )
    if not project:
        row.proposed_payload = {}
        return
    ledger.link(session, project, meeting, "meeting")
    if (kind == "task" and choice.conclusion_payload is not None) or (
        kind == "conclusion" and choice.task_payload is not None
    ):
        raise invalid("修改字段与目标类型不符")
    body = choice.task_payload if kind == "task" else choice.conclusion_payload
    payload = body.model_dump(mode="json", exclude_unset=True) if body is not None else {}
    target_id = getattr(old, kind + "_id") if old else target_id
    # 更新目标已在批次开始时核验；同批较早的选择可能刚好撤回了它的最后一份贡献。
    target = ledger.get_entity(session, project, kind, target_id, allow_deleted=True) if target_id else None
    needs_rebuild = bool(target and target.deleted)

    if kind == "task" and payload:
        # 用户只更正负责人或日期时，先推导其明确程度，再与原卡片默认值合并。
        payload = ledger.task_patch(payload, ledger.values(kind, target) if target else task_defaults(item))
    if action.startswith("create_"):
        defaults = (
            {"title": item.content[:255], **task_defaults(item)}
            if kind == "task"
            else {"content": item.content}
        )
        payload = {**defaults, **(old.patch if old else {}), **payload}
    if old:
        old.active = False
        payload = {**old.patch, **payload}
    payload.pop("deleted", None)
    payload.pop("legacy_status", None)
    target, event = ledger.write(
        session,
        project,
        kind,
        target,
        payload,
        meeting=meeting,
        item=item,
        origin=bool(old and old.action.startswith("create_")),
    )
    if old:
        event.sequence_no = old.sequence_no or old.id
    if old or needs_rebuild:
        ledger.rebuild(session, project.id, kind, target)
        event.after_snapshot = ledger.values(kind, target)
    setattr(row, "target_" + kind + "_id", target.id)
    row.proposed_payload = payload


def confirm(db, mid, body):
    scope = f"ledger_allocation:{mid}"
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True)
        digest, cached = replay(session, scope, body)
        if cached:
            return cached
        minutes, items = current(session, meeting)
        if (minutes.revision_no, meeting.allocation_revision) != (
            body.expected_minutes_revision,
            body.expected_allocation_revision,
        ):
            raise stale()
        ids = [a.minutes_item_id for a in body.allocations]
        drafts = {d.draft_key: d for d in body.new_projects}
        if len(set(ids)) != len(ids) or set(ids) - items.keys() or len(drafts) != len(body.new_projects):
            raise invalid("条目越界或编号重复")
        target_ids = destinations(session, mid, body.allocations, drafts)
        events = session.scalars(
            select(ProjectEvent)
            .where(
                ProjectEvent.meeting_id == mid,
                ProjectEvent.active.is_(True),
                ProjectEvent.patch.is_not(None),
                ProjectEvent.source_minutes_item_id.in_(ids),
            )
            .order_by(ProjectEvent.id)
        ).all()
        needed = set(target_ids) - {None}
        projects = {
            pid: session.get(Project, pid, with_for_update=True, populate_existing=True)
            for pid in sorted(needed | {e.project_id for e in events})
        }
        if any(not projects[pid] or projects[pid].deleted for pid in needed):
            raise invalid("所选项目不存在或已删除")
        for choice, pid in zip(body.allocations, target_ids):
            if pid is not None:
                if choice.target_task_id is not None:
                    ledger.get_entity(session, projects[pid], "task", choice.target_task_id)
                if choice.target_conclusion_id is not None:
                    ledger.get_entity(session, projects[pid], "conclusion", choice.target_conclusion_id)
        allocation = entries(session, mid)
        for choice, pid in zip(body.allocations, target_ids):
            iid = choice.minutes_item_id
            row = allocation.get(iid) or MeetingItemAllocation(meeting_id=mid, minutes_item_id=iid)
            previous = [e for e in events if e.source_minutes_item_id == iid]
            apply_choice(session, meeting, items[iid], row, choice, projects.get(pid), previous, projects)
            row.minutes_revision = minutes.revision_no
            session.add(row)
        meeting.allocation_revision += 1
        meeting.updated_at = utcnow()
        for p in projects.values():
            p.state_revision += 1
        audit(session, "meeting", mid, "allocation_update", None, body.model_dump(mode="json"))
        return remember(session, scope, body, digest, output(session, meeting))
