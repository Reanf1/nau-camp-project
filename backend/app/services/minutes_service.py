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
from .meeting_service import LOCK_FIELDS, latest_job, active_doc, audit, checked_document, clear_lock, meeting_row, minutes_row, require_unlocked, snapshot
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
    links = project_store.card_links(session, {i.id for i in items})
    for item in items:
        group = "pending_items" if item.confirmation_source == "unconfirmed" else {
            "conclusion": "conclusions", "action_item": "action_items"}[item.item_type]
        view = ItemOut.model_validate(item)
        if item.confirmation_source != "unconfirmed":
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
    if row.status == "generating" and row.lease_expires_at and row.lease_expires_at <= utcnow():
        fields["status"] = "saved" if row.document_id else "failed"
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
        row = minutes_row(session, mid)
        doc = checked_document(session, mid, body.expected_document_id)
        revision = row.revision_no if row else 0
        if body.expected_revision_no is not None and body.expected_revision_no != revision:
            raise AppError(409, 40901, "纪要版本已更新", {"revision_no": revision})
        require_unlocked(row)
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
            row.status = "saved"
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
            if (row.status != "generating" or _token(row) != token or row.revision_no != token[3]
                    or (current.id, current.content_hash) != token[1:3]
                    or not row.lease_expires_at or row.lease_expires_at <= utcnow()):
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
            row.status, row.last_generation_error = "saved", None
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
                row.status = "saved" if row.document_id else "failed"
                row.last_generation_error = exc.message if isinstance(exc, AppError) else "生成失败"
                clear_lock(row)
        raise


def _update_item(item, edit, grounder, meeting_date, index):
    fields = edit.model_fields_set
    if "source_refs" in fields:
        if edit.source_refs is None:
            raise AppError(422, 42212, "出处须为数组")
        refs = merge_refs(grounder.validate_manual(edit.source_refs, edit.content or item.content), grounder)
    if item.id is not None:
        # 先比较客户端回传值，避免同一截止日触发重新推算、覆盖原始相对时间。
        values = edit.model_dump(exclude_unset=True, exclude={"id", "confirm", "confirmation_source"})
        for key in ("content", "owner", "due_time_display"):
            if isinstance(values.get(key), str):
                values[key] = values[key].strip() or None
        if "source_refs" in fields:
            values["source_refs"] = refs
        changed = {key for key, value in values.items() if value != getattr(item, key)}
        if not changed and not edit.confirm and edit.confirmation_source in (None, item.confirmation_source):
            return False
        fields = changed
    if "content" in fields or item.id is None:
        if not (edit.content or "").strip():
            raise AppError(422, 42210, "条目内容不能为空", {"target": "item", "item_id": item.id,
                           "item_type": edit.item_type or item.item_type, "item_index": index})
        item.content = edit.content.strip()
    for key in ("item_type", "status", "owner_status", "due_date_status"):
        if key in fields and getattr(edit, key) is None:
            raise AppError(422, 42200, f"{key} 不能为空")
    for key in fields & {"item_type", "status", "owner", "due_date", "due_date_raw"}:
        setattr(item, key, getattr(edit, key))
    for key, state in (("owner", "owner_status"), ("due_date", "due_date_status")):
        value = getattr(item, key)
        if state in fields:
            setattr(item, state, getattr(edit, state))
        elif key in fields:
            missing = "tbd" if key == "due_date" and item.due_date_raw else "unmentioned"
            setattr(item, state, "explicit" if value else missing)
        elif key == "due_date" and "due_date_raw" in fields and not value:
            item.due_date_status = "tbd" if item.due_date_raw else "unmentioned"
        if getattr(item, state) != "explicit":
            setattr(item, key, None)
        elif not value:
            setattr(item, state, "tbd")
    if item.due_date_status == "unmentioned" and ("due_date" in fields or "due_date_status" in fields):
        item.due_date_raw = None
    if "owner" in fields:
        item.owner = (item.owner or "").strip() or None
        if not (edit.owner or "").strip():
            item.owner_status = "unmentioned"
    if "due_time_display" in fields:
        item.due_time_display = (edit.due_time_display or "").strip() or None
        item.due_date_raw = item.due_time_display
        item.due_date = resolve_date(item.due_time_display, meeting_date)
        item.due_date_status = "explicit" if item.due_date else "tbd" if item.due_time_display else "unmentioned"
    elif fields & {"due_date", "due_date_raw", "due_date_status"}:
        display = item.due_date.isoformat() if item.due_date else item.due_date_raw
        item.due_time_display = display[:128] if display else None
    if "source_refs" in fields:
        item.source_refs = refs
        if item.source_refs:
            item.evidence_status = "verified"
            if item.confidence >= 85 and item.confirmation_source != "unconfirmed":
                item.review_hint = None
        elif item.evidence_status != "needs_review":
            item.evidence_status = "manual"
    elif "content" in fields and item.evidence_status != "needs_review":
        item.evidence_status = "manual"
    if edit.confirm or edit.confirmation_source == "manual_confirmed":
        if item.item_type == "question":
            item.item_type = "conclusion"
        item.confirmation_source = "manual_confirmed"
        item.confidence = 100
        item.evidence_status = "verified" if item.source_refs else "manual"
        item.review_hint = None
    elif item.item_type == "question" or edit.confirmation_source == "unconfirmed":
        item.confirmation_source = "unconfirmed"
    elif item.confirmation_source != "unconfirmed":
        item.confirmation_source = "manual_confirmed"
    item.is_manually_edited = True
    return True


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
        before = _view(session, row).model_dump(mode="json")
        doc = session.get(MeetingDocument, row.document_id)
        grounder = Grounder(doc.id, doc.normalized_text, snapshot(session, doc))
        if "summary" in body.model_fields_set:
            if not (body.summary or "").strip():
                raise AppError(422, 42210, "摘要不能为空", {"target": "summary", "item_id": None, "item_type": None})
            row.summary = body.summary.strip()
        existing = {i.id:i for i in session.scalars(select(MinutesItem).where(
            MinutesItem.minutes_id == rid, MinutesItem.deleted_at.is_(None)))}
        ids = [e.id for e in body.items if e.id is not None] + body.delete_item_ids
        if len(ids) != len(set(ids)) or any(i not in existing for i in ids):
            raise AppError(422, 42200, "条目编号重复、已删除或不属于本纪要")
        changed_ids = list(body.delete_item_ids)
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
            if not _update_item(item, e, grounder, meeting.meeting_date, index):
                continue
            if e.id is not None:
                changed_ids.append(e.id)
            if not item.item_type:
                raise AppError(422, 42200, "新增条目须指定类型")
            if e.id is None or previous_type != item.item_type:
                ordinals[item.item_type] += 1
                item.ordinal = ordinals[item.item_type]
            if e.id is None:
                session.add(item)
        if changed_ids:
            date_warnings.clear(session, row.id, changed_ids)
        for item_id in body.delete_item_ids:
            existing[item_id].deleted_at = utcnow()
        if body.delete_item_ids:
            project_store.supersede(session, mid, body.delete_item_ids)
            meeting.allocation_revision += 1
        row.status = "saved"
        clear_lock(row)
        row.revision_no += 1
        session.flush()
        refs = row.summary_source_refs
        if "summary" in body.model_fields_set:
            row.summary_needs_regenerate = False
        elif changed_ids or any(e.id is None for e in body.items):
            row.summary_needs_regenerate = True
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
                refs.extend(merge_summary_refs(locator.validate_manual(group, row.summary), row.summary, locator))
        if row.summary != before["summary"] or "summary_source_refs" in body.model_fields_set:
            row.summary_source_refs = merge_summary_refs(refs, row.summary, grounder)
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
