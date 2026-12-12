"""以会议行串行化短写事务；模型在两次事务之间运行，不持有连接。"""
from collections import Counter
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, update

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import AuditLog, MeetingDocument, MeetingSegment, Minutes, MinutesItem
from app.schemas.api import ItemOut, MinutesOut, Ref
from .background import new_task
from . import date_warnings, llm_client, project_store
from .meeting_service import (LOCK_FIELDS, active_doc, audit, checked_versions, clear_lock, effective_minutes_state,
                              latest_job, meeting_row, minutes_row, require_unlocked, snapshot)
from .transcript import metadata_participants
from .datetime_parser import resolve_date
from .grounder import Grounder, merge_refs, merge_summary_refs
from .summary_builder import build_saved_summary, build_summary, saved_card_text
from .verifier import verify_items


def _view(session, row):
    groups = {"conclusions": [], "action_items": [], "pending_items": []}
    query = select(MinutesItem).where(MinutesItem.minutes_id == row.id, MinutesItem.deleted_at.is_(None))
    items = session.scalars(query.order_by(MinutesItem.ordinal, MinutesItem.id)).all()
    documents = {}

    def display_refs(refs, summary=None):
        # 旧稿可能含同段的多个区间，按各条引文绑定的文档补齐中间文字。
        if len({(r["document_id"], r["segment_index"]) for r in refs}) == len(refs):
            return merge_refs(refs, summary=summary)
        result = []
        for did in dict.fromkeys(r["document_id"] for r in refs):
            if did not in documents:
                doc = session.get(MeetingDocument, did)
                documents[did] = Grounder(did, doc.normalized_text, ())
            group = [r for r in refs if r["document_id"] == did]
            result.extend(merge_refs(group, documents[did], summary=summary))
        return result

    doc_ids = {r["document_id"] for i in items for r in i.source_refs}
    uncertain = set(session.execute(select(MeetingSegment.document_id, MeetingSegment.segment_index).where(
        MeetingSegment.document_id.in_(doc_ids), MeetingSegment.uncertain.is_(True))).all()) if doc_ids else set()
    links = project_store.card_links(session, {i.id for i in items if i.confirmation_source != "unconfirmed"})
    for item in items:
        group = "pending_items" if item.confirmation_source == "unconfirmed" else {
            "conclusion": "conclusions", "action_item": "action_items"}[item.item_type]
        view = ItemOut.model_validate(item)
        view.project_sync = links.get((item.id, item.item_type))
        view.source_refs = [Ref.model_validate(r) for r in display_refs(item.source_refs)]
        if any((r.document_id, r.segment_index) in uncertain for r in view.source_refs):
            previous = view.review_hint if view.review_hint != "建议优先检查" else None
            view.review_hint = "；".join(filter(None, (previous, "转写存疑·建议复核")))
        groups[group].append(view)
    groups["pending_items"].sort(key=lambda item: (item.review_hint is None, item.confidence, item.ordinal))
    fields = {key: getattr(row, key) for key in MinutesOut.model_fields if key not in groups and key != "date_change_warnings"}
    fields["date_change_warnings"] = date_warnings.list_for(session, row.id)
    fields["summary_source_refs"] = display_refs(row.summary_source_refs, row.summary)
    fields["status"], fields["revision_no"] = effective_minutes_state(row)
    return MinutesOut(**fields, **groups)


def get(db, mid):
    with db.read() as session:
        meeting_row(session, mid)
        row = minutes_row(session, mid)
        if not row:
            raise AppError(404, 40401, "会议尚未生成纪要")
        return _view(session, row)


def saved_for_export(db, minutes_id):
    with db.read() as session:
        row = session.get(Minutes, minutes_id)
        if not row or row.document_id is None:
            raise AppError(404, 40401, "没有可导出的已保存纪要")
        meeting = meeting_row(session, row.meeting_id)
        return meeting, _view(session, row)


def _token(row):
    return tuple(getattr(row, key) for key in LOCK_FIELDS)


def _summary_cards(session, rid):
    query = select(MinutesItem).where(MinutesItem.minutes_id == rid, MinutesItem.deleted_at.is_(None))
    rows = session.scalars(query.order_by(MinutesItem.ordinal, MinutesItem.id))
    cards = [ItemOut.model_validate(i).model_dump(mode="json") for i in rows]
    # 旧署名有时也在卡片正文中。只读取人工改过的行动项的历史字段，不把已删卡片送入模型。
    previous = {c["id"]: [] for c in cards if c["item_type"] == "action_item" and c["is_manually_edited"]}
    if previous:
        edits = select(AuditLog.before_json).where(AuditLog.biz_id == rid, AuditLog.biz_type == "minutes",
                                                  AuditLog.action == "edit", AuditLog.before_json.is_not(None))
        for before in session.scalars(edits.order_by(AuditLog.id.desc())):
            for group in ("action_items", "pending_items"):
                for old in before.get(group, []):
                    if old["id"] in previous:
                        values = old.get("owner"), old.get("due_date_raw")
                        if values not in previous[old["id"]]:
                            previous[old["id"]].append(values)
    for card in cards:
        history = previous.get(card["id"], ())
        card["summary_content"] = saved_card_text(card, history)
        card["assignment_changed"] = any((card["owner"], card["due_date_raw"]) != pair for pair in history)
    return cards


def generate(db, config, mid, body, queue=None):
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True)
        doc, row = checked_versions(session, mid, body)
        job = latest_job(session, mid)
        if (job and job.status != "confirmed") or not doc:
            raise AppError(409, 40905, "请先确认录音校对稿")
        regenerate = body.mode == "regenerate"
        scope = body.scope
        if scope != "all" and (not row or row.document_id is None):
            raise AppError(409, 40908, "请先生成完整纪要，再分项重新生成")
        if regenerate and not body.confirm_overwrite:
            raise AppError(409, 40908, "重新生成将覆盖旧稿，请先确认")
        if row and not regenerate and row.document_id and (row.generation_attempt_id or "").startswith(("s-", "i-")):
            # 分项生成中断时，ensure 复用旧稿，避免把局部覆盖扩大到全部内容。
            clear_lock(row)
        if row and row.status == "saved" and not regenerate:
            result = _view(session, row)
            return new_task(session, "minutes_generate", "生成纪要 · " + meeting.title, mid=mid, result=result) if queue else result
        # 已获确认的重生成若中断，ensure 可在租约到期后接手同一版原文。
        overwrites = regenerate or bool(row and row.document_id)
        if queue:
            llm_client.require_available(config)
        if row is None:
            row = Minutes(meeting_id=mid)
            session.add(row)
            session.flush()
        row.status = "generating"
        row.generation_attempt_id = {"summary": "s-", "items": "i-", "all": ""}[scope] + uuid4().hex
        row.target_document_id, row.source_content_hash, row.base_revision_no = doc.id, doc.content_hash, row.revision_no
        row.lease_expires_at = datetime.max.replace(microsecond=0) if queue else utcnow() + timedelta(seconds=config.llm_total_timeout_seconds + 30)
        token, rid, meeting_date = _token(row), row.id, meeting.meeting_date
        metadata = dict(title=meeting.title, meeting_date=meeting_date.isoformat(),
                        meeting_hour=meeting.meeting_hour, participants=meeting.participants)

        task = new_task(session, "minutes_generate", ("重新生成纪要 · " if regenerate else "生成纪要 · ") + meeting.title,
                        mid=mid, attempt=row.generation_attempt_id) if queue else None

    def work():
        return finish_generation(db, config, mid, token, rid, meeting_date, metadata, body, overwrites)

    return queue.dispatch(task, work) if queue else work()


def finish_generation(db, config, mid, token, rid, meeting_date, metadata, body, overwrites):
    scope = body.scope

    try:
        # 建立一致的只读快照后立即释放连接，调用模型时不占事务。
        with db.read() as session:
            source = session.get(MeetingDocument, token[1])
            spans = snapshot(session, source)
            grounder = Grounder(source.id, source.normalized_text, spans)
            if scope == "summary":
                cards = _summary_cards(session, rid)
        if scope == "summary":
            sections = llm_client.extract_summary(db, config, rid, spans, metadata, cards, body.guidance)
            summary, refs = build_saved_summary(sections, cards, grounder, meeting_date, metadata)
        else:
            if config.llm_mode == "mock":
                # 全稿只核验一次，跨窗口也可引用开头的参会名单。
                people = metadata_participants(grounder.text, spans, supplied=metadata["participants"])
                metadata = {**metadata, "participants": people}
            result = llm_client.extract(db, config, rid, spans, metadata, body.guidance)
            people = metadata["participants"] or metadata_participants(grounder.text, spans, result.participants)
            items = verify_items(result.items, grounder, meeting_date, metadata)
            if scope == "all":
                summary, refs = build_summary(result.summary, items, grounder, meeting_date, metadata)
        with db.write() as session:
            meeting = meeting_row(session, mid, lock=True)
            row, current = minutes_row(session, mid), active_doc(session, mid)
            status, revision = effective_minutes_state(row)
            if (status != "generating" or _token(row) != token or revision != token[3]
                    or (current.id, current.content_hash) != token[1:3]):
                raise AppError(409, 40901, "本次生成已过期，已保留当前版本")
            before = _view(session, row).model_dump(mode="json") if row.document_id else None
            if before:
                before["status"] = "saved"
            if scope != "summary":
                if overwrites:
                    date_warnings.clear(session, row.id)
                    session.execute(update(MinutesItem).where(MinutesItem.minutes_id == rid, MinutesItem.deleted_at.is_(None))
                                    .values(deleted_at=utcnow()))
                    project_store.supersede(session, mid)
                    meeting.allocation_revision += 1
                ordinals = Counter()
                for item in items:
                    kind = item["item_type"]
                    ordinals[kind] += 1
                    item["source_refs"] = merge_refs(item["source_refs"], grounder)
                    session.add(MinutesItem(minutes_id=rid, ordinal=ordinals[kind], **item))
                row.document_id, row.needs_regenerate = current.id, False
                if not meeting.participants:
                    meeting.participants = people
            if scope != "items":
                row.summary, row.summary_source_refs = summary, refs
            row.summary_needs_regenerate = scope == "items"
            row.last_generation_error = None
            if scope == "summary":
                project_store.advance_minutes_revision(session, row)
            else:
                row.revision_no += 1
            row.model_name = meeting.model_name = "mock" if config.llm_mode == "mock" else config.llm_model
            row.prompt_version = llm_client.PROMPT_VERSION
            clear_lock(row)
            session.flush()
            after = _view(session, row)
            if overwrites:
                action = "regenerate_overwrite" if scope == "all" else f"regenerate_{scope}"
                audit(session, "minutes", rid, action, before, after.model_dump(mode="json"))
            return after
    except Exception as exc:
        with db.write() as session:
            meeting_row(session, mid, lock=True, include_deleted=True)
            row = minutes_row(session, mid)
            if _token(row) == token:
                row.last_generation_error = exc.message if isinstance(exc, AppError) else "生成失败"
                clear_lock(row)
        raise


LEGACY_DUE_FIELDS = {"due_date", "due_date_raw", "due_date_status"}


def _item_changes(item, edit, grounder, index):
    """先按请求选用日期字段，再比较规范化后的值，保留未改动的相对期限。"""
    fields = edit.model_fields_set - {"id", "confirm", "confirmation_source"}
    if "due_time_display" in fields:
        fields -= LEGACY_DUE_FIELDS
    if (item.id is None or "content" in fields) and not (edit.content or "").strip():
        raise AppError(422, 42210, "条目内容不能为空", {"target": "item", "item_id": item.id,
                       "item_type": edit.item_type or item.item_type, "item_index": index})
    changes = {}
    for key in fields:
        value, old = getattr(edit, key), getattr(item, key)
        if key in ("item_type", "status", "owner_status", "due_date_status") and value is None:
            raise AppError(422, 42200, f"{key} 不能为空")
        if key in ("content", "owner", "due_time_display"):
            value = (value or "").strip() or None
        elif key == "source_refs":
            if value is None:
                raise AppError(422, 42212, "出处须为数组")
            value = merge_refs(grounder.validate_manual(value, edit.content or item.content), grounder)
            old = merge_refs(old or [], grounder)
        if item.id is None or value != old:
            changes[key] = value
    return changes


def _normalize_owner(item, changes):
    if "owner" in changes:
        if not item.owner:
            item.owner_status = "unmentioned"
        elif "owner_status" not in changes:
            item.owner_status = "explicit"
    if item.owner_status != "explicit":
        item.owner = None
    elif not item.owner:
        item.owner_status = "tbd"


def _normalize_deadline(item, changes, meeting_date):
    display_changed = "due_time_display" in changes
    if display_changed:
        item.due_date_raw = item.due_time_display
        item.due_date = resolve_date(item.due_time_display, meeting_date)
    elif LEGACY_DUE_FIELDS.isdisjoint(changes):
        return
    if "due_date_status" not in changes:
        item.due_date_status = "explicit" if item.due_date else "tbd" if item.due_date_raw else "unmentioned"
    if item.due_date_status != "explicit":
        item.due_date = None
    elif not item.due_date:
        item.due_date_status = "tbd"
    if item.due_date_status == "unmentioned":
        item.due_date_raw = None
    if not display_changed:
        display = item.due_date.isoformat() if item.due_date else item.due_date_raw
        item.due_time_display = display[:128] if display else None


def _apply_review(item, changes, confirmation):
    if "source_refs" in changes and item.source_refs:
        item.evidence_status = "verified"
        if item.confidence >= 85 and item.confirmation_source != "unconfirmed":
            item.review_hint = None
    elif ("source_refs" in changes or "content" in changes) and item.evidence_status != "needs_review":
        item.evidence_status = "manual"
    if item.item_type == "question" or confirmation == "unconfirmed":
        item.confirmation_source = "unconfirmed"
    elif item.confirmation_source != "unconfirmed":
        item.confirmation_source = "manual_confirmed"


def _manual_confirmation(item, changes):
    """编辑过正文不等于已完成核验，按本次最终出处计算完整确认状态。"""
    kind = changes.get("item_type", item.item_type)
    refs = changes.get("source_refs", item.source_refs)
    return dict(item_type="conclusion" if kind == "question" else kind, confirmation_source="manual_confirmed",
                confidence=100, evidence_status="verified" if refs else "manual", review_hint=None)


def _update_item(item, edit, grounder, meeting_date, index, has_warning):
    changes = _item_changes(item, edit, grounder, index)
    if not changes and not edit.confirm and edit.confirmation_source in (None, item.confirmation_source):
        return False
    manual = edit.confirm or edit.confirmation_source == "manual_confirmed"
    if manual:
        target = _manual_confirmation(item, changes)
        # 即使属性已齐全，明确确认仍可单独关闭这条事项的改期提醒。
        if not changes and not has_warning and all(getattr(item, key) == value for key, value in target.items()):
            return False
        changes.update(target)
    for key, value in changes.items():
        setattr(item, key, value)
    _normalize_owner(item, changes)
    _normalize_deadline(item, changes, meeting_date)
    if not manual:
        _apply_review(item, changes, edit.confirmation_source)
    item.is_manually_edited = True
    return True


def _allocation_source(item):
    # 核验分数和改期提醒独立于台账，比较归属页可用的实际来源字段。
    return (item.item_type, item.content, item.status, item.owner, item.owner_status, item.due_date,
            item.due_date_raw, item.due_date_status, item.due_time_display, item.source_refs)


def edit(db, rid, body):
    # 先查稳定的父键，再以与生成流程相同的顺序加锁；防止 MySQL 交叉锁等待。
    with db.read() as session:
        mid = session.scalar(select(Minutes.meeting_id).where(Minutes.id == rid))
    if mid is None:
        raise AppError(404, 40401, "纪要不存在")
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True)
        row = minutes_row(session, mid)
        require_unlocked(row)
        if row.document_id is None:
            raise AppError(404, 40401, "尚无已保存的纪要")
        if row.revision_no != body.revision_no:
            raise AppError(409, 40901, "纪要版本已更新", {"revision_no": row.revision_no})
        current = _view(session, row)
        before = current.model_dump(mode="json")
        doc = session.get(MeetingDocument, row.document_id)
        grounder = Grounder(doc.id, doc.normalized_text, snapshot(session, doc))
        summary = row.summary
        if "summary" in body.model_fields_set:
            if not (body.summary or "").strip():
                raise AppError(422, 42210, "摘要不能为空", {"target": "summary", "item_id": None, "item_type": None})
            summary = body.summary.strip()
        existing = {i.id:i for i in session.scalars(select(MinutesItem).where(
            MinutesItem.minutes_id == rid, MinutesItem.deleted_at.is_(None)))}
        ids = [e.id for e in body.items if e.id is not None] + body.delete_item_ids
        if len(ids) != len(set(ids)) or any(i not in existing for i in ids):
            raise AppError(422, 42200, "条目编号重复、已删除或不属于本纪要")
        changed_ids = list(body.delete_item_ids)
        superseded_ids = list(body.delete_item_ids)
        changed_sources = []
        warned_ids = {warning.item_id for warning in current.date_change_warnings}
        ordinals = Counter()
        for item in existing.values():
            ordinals[item.item_type] = max(ordinals[item.item_type], item.ordinal)
        for index, e in enumerate(body.items):
            if e.id is None:
                item = MinutesItem(minutes_id=rid, item_type=e.item_type, evidence_status="manual",
                                   owner_status="unmentioned", due_date_status="unmentioned", confidence=100)
            else:
                item = existing[e.id]
            previous_type = item.item_type
            source = _allocation_source(item)
            was_confirmed = item.confirmation_source != "unconfirmed"
            if not _update_item(item, e, grounder, meeting.meeting_date, index, e.id in warned_ids):
                continue
            if e.id is not None:
                changed_ids.append(e.id)
                if was_confirmed and (item.confirmation_source == "unconfirmed" or previous_type != item.item_type):
                    superseded_ids.append(e.id)
                elif source != _allocation_source(item):
                    changed_sources.append(e.id)
            if not item.item_type:
                raise AppError(422, 42200, "新增条目须指定类型")
            if e.id is None or previous_type != item.item_type:
                ordinals[item.item_type] += 1
                item.ordinal = ordinals[item.item_type]
            if e.id is None:
                session.add(item)
        refs = before["summary_source_refs"]
        if "summary_source_refs" in body.model_fields_set:
            if body.summary_source_refs is None:
                raise AppError(422, 42212, "摘要出处须为数组")
            # 摘要和卡片可独立生成，历史摘要引用继续绑定它自己的原文版本。
            docs = {r["document_id"] for r in row.summary_source_refs} | {row.document_id, active_doc(session, mid).id}
            refs = []
            for did in dict.fromkeys(r.document_id for r in body.summary_source_refs):
                source = session.get(MeetingDocument, did) if did in docs else None
                if not source or source.meeting_id != mid:
                    raise AppError(422, 42212, "摘要出处不属于该纪要的原文版本")
                locator = grounder if did == doc.id else Grounder(did, source.normalized_text, snapshot(session, source))
                group = [r for r in body.summary_source_refs if r.document_id == did]
                refs.extend(merge_summary_refs(locator.validate_manual(group, summary), summary, locator))
        elif summary != row.summary:
            refs = merge_summary_refs(refs, summary, grounder)

        # 回传未修改的稿件不产生新版本，也不改变改期提醒、摘要标记和材料同步状态。
        items_changed = bool(changed_ids) or any(e.id is None for e in body.items)
        summary_changed = summary != row.summary or refs != before["summary_source_refs"]
        if not items_changed and not summary_changed:
            return current
        if changed_ids:
            date_warnings.clear(session, row.id, changed_ids)
        for item_id in body.delete_item_ids:
            existing[item_id].deleted_at = utcnow()
        # 正式事项退回待确认或改变类型时，保留旧贡献供用户逐条决定保留或撤回。
        if superseded_ids:
            project_store.supersede(session, mid, superseded_ids)
            meeting.allocation_revision += 1
        if "summary" in body.model_fields_set:
            row.summary_needs_regenerate = False
        elif items_changed:
            row.summary_needs_regenerate = True
        if summary_changed:
            row.summary, row.summary_source_refs = summary, refs
        clear_lock(row)
        project_store.advance_minutes_revision(session, row, changed_sources)
        session.flush()
        after = _view(session, row)
        audit(session, "minutes", rid, "edit", before, after.model_dump(mode="json"))
        return after


def dismiss_warnings(db, mid):
    with db.write() as session:
        meeting_row(session, mid, lock=True)
        row = minutes_row(session, mid)
        if not row or not row.document_id:
            raise AppError(404, 40401, "尚无已保存的纪要")
        require_unlocked(row)
        date_warnings.clear(session, row.id)
        return _view(session, row)
