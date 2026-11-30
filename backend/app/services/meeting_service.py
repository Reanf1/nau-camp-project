"""会议、原文版本和审计的事务边界。"""
from dataclasses import asdict

from sqlalchemy import or_, select

from app.core.errors import AppError
from app.core.trace import trace_id
from app.db.base import utcnow
from app.models import AuditLog, Meeting, MeetingDocument, MeetingSegment, Minutes
from app.schemas.api import AuditOut, DocumentOut, MeetingOut
from .transcript import Slice, prepare

LOCK_FIELDS = ("generation_attempt_id", "target_document_id", "source_content_hash", "base_revision_no")


def clear_lock(row):
    for field in (*LOCK_FIELDS, "lease_expires_at"):
        setattr(row, field, None)


def meeting_row(session, mid, *, lock=False, include_deleted=False):
    query = select(Meeting).where(Meeting.id == mid)
    if lock:
        query = query.with_for_update()
    row = session.scalar(query)
    if not row or (row.deleted and not include_deleted):
        raise AppError(404, 40401, "会议不存在或已删除")
    return row


def minutes_row(session, mid):
    return session.scalar(select(Minutes).where(Minutes.meeting_id == mid))


def active_doc(session, mid):
    doc = session.scalar(select(MeetingDocument).where(MeetingDocument.active_meeting_id == mid))
    if not doc:
        raise AppError(404, 40401, "会议没有生效原文")
    return doc


def require_unlocked(row):
    if row and row.status == "generating" and row.lease_expires_at and row.lease_expires_at > utcnow():
        raise AppError(409, 40902, "纪要正在生成，请稍后重试")


def audit(session, kind, bid, action, before, after):
    session.add(AuditLog(biz_type=kind, biz_id=bid, action=action, before_json=before,
                         after_json=after, trace_id=trace_id.get()))


def segment_rows(session, doc_id):
    return session.scalars(select(MeetingSegment).where(MeetingSegment.document_id == doc_id)
                           .order_by(MeetingSegment.segment_index)).all()


def snapshot(session, doc):
    return [Slice(s.segment_index, s.speaker, s.text, s.char_start, s.char_end, s.uncertain)
            for s in segment_rows(session, doc.id)]


def document_out(session, doc, deleted=False):
    return DocumentOut(id=doc.id, meeting_id=doc.meeting_id, raw_text=doc.raw_text,
                       normalized_text=doc.normalized_text, char_count=doc.char_count, version=doc.version,
                       is_active=doc.active_meeting_id is not None, is_deleted=deleted, content_hash=doc.content_hash,
                       estimated_tokens=doc.estimated_tokens, segments=segment_rows(session, doc.id))


def _insert_document(session, meeting, raw, prepared, version):
    normalized, digest, spans = prepared
    doc = MeetingDocument(meeting_id=meeting.id, active_meeting_id=meeting.id, version=version,
                          raw_text=raw, normalized_text=normalized, content_hash=digest,
                          char_count=len(normalized), estimated_tokens=(len(normalized.encode()) + 3) // 4)
    session.add(doc)
    session.flush()
    session.add_all([MeetingSegment(document_id=doc.id, **asdict(s)) for s in spans])
    if not meeting.participants:
        meeting.participants = list(dict.fromkeys(s.speaker for s in spans if s.speaker))
    return doc


def create(db, config, body):
    prepared = prepare(body.raw_text, config.t1_max_chars)
    with db.write() as session:
        meeting = Meeting(title=(body.title or "").strip() or "未命名会议", meeting_date=body.meeting_date,
                          participants=list(dict.fromkeys(p.strip() for p in body.participants or [] if p.strip())))
        session.add(meeting)
        session.flush()
        _insert_document(session, meeting, body.raw_text, prepared, 1)
        session.flush()
        return MeetingOut.model_validate(meeting)


def list_meetings(db, q):
    with db.read() as session:
        query = select(Meeting).where(Meeting.deleted.is_(False))
        if q and q.strip():
            query = query.where(Meeting.title.contains(q.strip(), autoescape=True))
        return [MeetingOut.model_validate(row) for row in session.scalars(query.order_by(Meeting.id.desc()))]


def get(db, mid):
    with db.read() as session:
        return MeetingOut.model_validate(meeting_row(session, mid))


def delete(db, mid):
    with db.write() as session:
        m = meeting_row(session, mid, lock=True)
        require_unlocked(minutes_row(session, mid))
        m.deleted = True
        audit(session, "meeting", mid, "delete", {"deleted": False}, {"deleted": True})
        session.flush()
        return MeetingOut.model_validate(m)


def replace_document(db, config, mid, body):
    prepared = prepare(body.raw_text, config.t1_max_chars)
    with db.write() as session:
        m = meeting_row(session, mid, lock=True)
        minutes = minutes_row(session, mid)
        require_unlocked(minutes)
        if minutes and minutes.document_id is not None and not body.confirm_overwrite:
            raise AppError(409, 40908, "已有保存的纪要，请确认修改原文")
        old = active_doc(session, mid)
        old.active_meeting_id = None
        session.flush()
        doc = _insert_document(session, m, body.raw_text, prepared, old.version+1)
        if minutes:
            minutes.needs_regenerate = True
            if minutes.status == "generating":
                # 能通过上面的互斥检查说明旧租约已过期；换原文使旧尝试立即失效。
                minutes.status = "saved" if minutes.document_id else "failed"
                clear_lock(minutes)
        audit(session, "meeting", mid, "replace_document", {"document_id": old.id, "version": old.version},
              {"document_id": doc.id, "version": doc.version})
        session.flush()
        return document_out(session, doc)


def document(db, mid, did=None):
    with db.read() as session:
        m = meeting_row(session, mid, include_deleted=did is not None)
        doc = active_doc(session, mid) if did is None else session.get(MeetingDocument, did)
        if not doc or doc.meeting_id != mid:
            raise AppError(404, 40401, "找不到该会议的原文版本")
        return document_out(session, doc, m.deleted)


def history(db, mid):
    with db.read() as session:
        meeting_row(session, mid)
        mids = select(Minutes.id).where(Minutes.meeting_id == mid)
        query = select(AuditLog).where(or_(
            (AuditLog.biz_type == "meeting") & (AuditLog.biz_id == mid),
            (AuditLog.biz_type == "minutes") & AuditLog.biz_id.in_(mids))).order_by(AuditLog.id.desc())
        return [AuditOut.model_validate(row) for row in session.scalars(query)]
