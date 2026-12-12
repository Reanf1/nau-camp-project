"""确认归属与写入台账共享一个事务。每个正式事项最多保留一个当前目标。"""

from collections import defaultdict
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
from .project_store import check_project_names, invalid, needs_resync, project_row, refs_with_meetings, remember, replay, stale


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
    query = select(MeetingItemAllocation).filter_by(meeting_id=mid)
    return {row.minutes_item_id: row for row in session.scalars(query)}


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
        fields = task_defaults(item)
        fields.update(
            minutes_item_id=iid,
            needs_resync=bool(row and needs_resync(row, minutes)),
            item_type=item.item_type,
            content=item.content,
            item_status=item.status,
            status=status,
            allocation_status=status,
            source_refs=refs_with_meetings(session, item.source_refs),
            suggestion=row.suggestion if status == "suggested" else None,
            confirmed_at=row.confirmed_at if row else None,
            project_id=row.project_id if row else None,
            proposed_new_project_name=row.proposed_new_project_name if row else None,
            draft_key=row.draft_key if row else None,
            target_action=row.target_action if row else None,
            target_task_id=tid,
            target_conclusion_id=cid,
            proposed_payload=(row.proposed_payload or {}) if row else {},
            applied_project_id=row.project_id if applied else None,
            applied_task_id=tid if applied else None,
            applied_conclusion_id=cid if applied else None,
            applied_payload=ledger.values(kind, applied) if applied else None,
        )
        if fresh_suggestions is not None:
            # 只有主动请求建议的响应才可覆盖本次展示。GET 始终回显用户的确认结果。
            fresh = fresh_suggestions[iid]
            fields.update(fresh, suggestion=fresh)
        rows.append(fields)
    return AllocationsOut(
        meeting_id=meeting.id,
        allocation_revision=meeting.allocation_revision,
        minutes_revision=minutes.revision_no,
        allocations=rows, stale_items=stale_items.list_for(session, mid=meeting.id),
    )


def _suggestion_context(session, meeting, items):
    mid = meeting.id
    projects = []
    for project in session.scalars(select(Project).filter_by(deleted=False).order_by(Project.id)):
        brief = dict(id=project.id, name=project.name, description=project.description)
        for kind, model in ledger.MODELS.items():
            query = select(model).filter_by(project_id=project.id, deleted=False).order_by(model.id)
            brief[kind + "s"] = [
                dict(id=row.id, code=ledger.code(kind, row), **ledger.values(kind, row))
                for row in session.scalars(query)
            ]
        projects.append(brief)
    document = select(MeetingDocument.normalized_text).filter_by(active_meeting_id=mid)
    return dict(
        title=meeting.title,
        transcript=session.scalar(document) or "",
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
        context = _suggestion_context(session, meeting, items)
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
            if row.status == "superseded":
                # 转正后的新建议只随本次响应返回，不能覆盖仍需人工处置的旧贡献。
                continue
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


def draft_targets(session, mid, choices, drafts):
    """命名锁先于项目锁，版本校验完成前只读取草稿映射。"""
    keys = {c.draft_key for c in choices if c.draft_key} | drafts.keys()
    if not keys:
        return {}, []
    query = select(MeetingDraftProject, Project.deleted).outerjoin(Project).where(
        MeetingDraftProject.meeting_id == mid, MeetingDraftProject.draft_key.in_(keys)
    )
    resolved, obsolete = {}, []
    for mapping, deleted in session.execute(query):
        if deleted is False:
            resolved[mapping.draft_key] = mapping.project_id
        else:
            obsolete.append(mapping)
    if drafts:
        reused = [d.name for key, d in drafts.items() if key in resolved]
        check_project_names(session, [d.name for d in drafts.values()], reused=reused)
    return resolved, obsolete


def _target_action(item, choice, project):
    action = choice.target_action
    if project is None:
        targets = (action, choice.target_task_id, choice.target_conclusion_id)
        if any(targets) or choice.task_payload or choice.conclusion_payload:
            raise invalid("暂不归属时请清空目标与修改字段")
        return None
    action = action or ("create_task" if item.item_type == "action_item" else "create_conclusion")
    try:
        project_llm.check_target(item.item_type, action, choice.target_task_id, choice.target_conclusion_id)
    except ValueError as exc:
        raise invalid(str(exc)) from exc
    return action


def _retained_event(session, previous, project_id, kind, action, target_id):
    for event in reversed(previous):
        entity_id = getattr(event, kind + "_id")
        if event.project_id != project_id or not entity_id:
            continue
        if entity_id == target_id:
            return event
        if action.startswith("create_") and event.action == action:
            if not session.get(ledger.MODELS[kind], entity_id).deleted:
                return event
    return None


def _withdraw_other_events(session, meeting, item, previous, retained, projects):
    # 升级前一个事项可能产生多个旧审批记录；仅保留本次选择的目标，其余贡献全部撤回。
    by_project = defaultdict(list)
    for event in previous:
        # 切换事项类型后，原类型的贡献单独复核，提交新类型归属不能顺带撤回。
        if event is not retained and event.source_item_type in (None, item.item_type):
            by_project[event.project_id].append(event)
    for pid in sorted(by_project):
        for detail in ledger.withdraw(session, projects[pid], by_project[pid]):
            kind = detail["entity_type"]
            action = "delete" if detail["disposition"] == "deleted" else "update"
            event = ProjectEvent(
                project_id=pid, action=f"{action}_{kind}", source_kind="meeting", meeting_id=meeting.id,
                target_code=detail["code"], target_title=detail["title"],
                before_snapshot=detail["before_snapshot"],
                after_snapshot=detail["after_snapshot"],
                **ledger.item_source(session, item),
                **{kind + "_id": detail["id"]},
            )
            session.add(event)


def _submitted_fields(kind, choice):
    if (kind == "task" and choice.conclusion_payload is not None) or (
        kind == "conclusion" and choice.task_payload is not None
    ):
        raise invalid("修改字段与目标类型不符")
    body = choice.task_payload if kind == "task" else choice.conclusion_payload
    return body.model_dump(mode="json", exclude_unset=True) if body is not None else {}


def _choice_payload(kind, payload, item, target, previous_patch, creating):
    if kind == "task" and payload:
        # 用户只更正负责人或日期时，先推导其明确程度，再与原卡片默认值合并。
        payload = ledger.task_patch(payload, ledger.values(kind, target) if target else task_defaults(item))
    # 同一目标再次确认：用户本次指定的字段优先，其次是原有贡献，最后才是新建默认值。
    payload = {**previous_patch, **payload}
    if creating:
        defaults = {"content": item.content}
        if kind == "task":
            defaults = {"title": item.content[:255], **task_defaults(item)}
        payload = {**defaults, **payload}
    payload.pop("deleted", None)
    payload.pop("legacy_status", None)
    return payload


def apply_choice(session, meeting, item, row, choice, project, previous, projects):
    action = _target_action(item, choice, project)
    kind = action.split("_")[1] if action else None
    target_id = choice.target_task_id or choice.target_conclusion_id
    old = _retained_event(session, previous, project.id, kind, action, target_id) if project else None
    # 转正后选择新建时复用目标与事件顺序，字段从当前卡片重新取值。
    previous_patch = old.patch if old and not (row.status == "superseded" and action.startswith("create_")) else {}
    _withdraw_other_events(session, meeting, item, previous, old, projects)

    row.project_id = project.id if project else None
    row.draft_key = choice.draft_key
    row.status = "confirmed" if project else "unassigned"
    row.suggestion = row.proposed_new_project_name = None
    row.confirmed_at = utcnow()
    row.target_action = action
    row.target_task_id = row.target_conclusion_id = None
    if not project:
        row.proposed_payload = {}
        return

    ledger.link(session, project, meeting, "meeting")
    payload = _submitted_fields(kind, choice)
    target_id = getattr(old, kind + "_id") if old else target_id
    # 更新目标已在批次开始时核验；同批较早的选择可能刚好撤回了它的最后一份贡献。
    target = ledger.get_entity(session, project, kind, target_id, allow_deleted=True) if target_id else None
    needs_rebuild = bool(target and target.deleted)

    payload = _choice_payload(kind, payload, item, target, previous_patch, action.startswith("create_"))
    if old:
        old.active = False
    target, event = ledger.write(
        session, project, kind, target, payload, meeting=meeting, item=item,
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
            # 旧版成功快照没有整组凭据，不能把当前事件冒充为旧页看到的事件。
            for stale_item in cached.get("stale_items", []):
                stale_item.setdefault("event_ids", [])
            for row in cached["allocations"]:
                row.setdefault("needs_resync", False)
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
        resolved, obsolete = draft_targets(session, mid, body.allocations, drafts)
        target_ids = [resolved.get(c.draft_key, c.project_id) for c in body.allocations]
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
        # meeting_row 已锁住本场会议，再按项目 ID 升序获取全部受影响的项目锁。
        projects = {
            pid: session.get(Project, pid, with_for_update=True, populate_existing=True)
            for pid in sorted(needed | {e.project_id for e in events})
        }
        if any(not projects[pid] or projects[pid].deleted for pid in needed):
            raise invalid("所选项目不存在或已删除")
        for choice, pid in zip(body.allocations, target_ids):
            if pid is None:
                continue
            for kind, eid in (("task", choice.target_task_id), ("conclusion", choice.target_conclusion_id)):
                if eid is None:
                    continue
                expected = choice.expected_target_revision if choice.target_action == "update_" + kind else None
                target = ledger.get_entity(session, projects[pid], kind, eid, allow_deleted=expected is not None)
                if expected is not None and expected != target.revision_no:
                    raise AppError(409, 40901, "项目条目版本已更新", {"revision_no": target.revision_no})
                if target.deleted:
                    raise AppError(404, 40401, "该项目中找不到对应条目")
        # 兼容旧库的失效映射。先释放唯一键，再按首次出现顺序建项目。
        for mapping in obsolete:
            session.delete(mapping)
        for choice in body.allocations:
            key = choice.draft_key
            if key is None or key in resolved:
                continue
            if key not in drafts:
                raise invalid("请提供新建项目的名称及建议编号")
            draft = drafts[key]
            project = Project(name=draft.name, description=draft.description)
            session.add(project)
            session.flush()
            projects[project.id] = project
            resolved[key] = project.id
            session.add(MeetingDraftProject(meeting_id=mid, draft_key=key, project_id=project.id))
        by_item = defaultdict(list)
        for event in events:
            by_item[event.source_minutes_item_id].append(event)
        allocation = entries(session, mid)
        for choice in body.allocations:
            pid = resolved.get(choice.draft_key, choice.project_id)
            iid = choice.minutes_item_id
            row = allocation.get(iid) or MeetingItemAllocation(meeting_id=mid, minutes_item_id=iid)
            apply_choice(session, meeting, items[iid], row, choice, projects.get(pid), by_item[iid], projects)
            row.minutes_revision = minutes.revision_no
            session.add(row)
        meeting.allocation_revision += 1
        meeting.updated_at = utcnow()
        for p in projects.values():
            p.state_revision += 1
        audit(session, "meeting", mid, "allocation_update", None, body.model_dump(mode="json"))
        return remember(session, scope, body, digest, output(session, meeting))
