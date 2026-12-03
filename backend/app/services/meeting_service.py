"""会议、原文版本和审计的事务边界。"""
from dataclasses import asdict
import re

from sqlalchemy import or_, select

from app.core.errors import AppError
from app.core.trace import trace_id
from app.db.base import utcnow
from app.models import AuditLog, Meeting, MeetingDocument, MeetingSegment, Minutes
from app.models.projects import MeetingProject, Project, SpeechJob
from app.schemas.api import AuditOut, DocumentOut, LinkedProjectSummary, MeetingOut, Segment
from .project_cleanup import remove_meeting
from .project_store import invalidate, project_row
from .transcript import NON_SPEAKER, Slice, prepare, prepare_proof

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
    rows = session.scalars(select(MeetingSegment).where(MeetingSegment.document_id == doc_id)
                           .order_by(MeetingSegment.segment_index))
    segments = []
    for row in rows:
        segment = Segment.model_validate(row)
        # 旧稿已保存的段号和坐标仍被引用，只在读取时纠正误存的说话人。
        if segment.speaker and re.fullmatch(NON_SPEAKER, segment.speaker):
            segment.speaker = segments[-1].speaker if segments else None
        segments.append(segment)
    return segments


def snapshot(session, doc):
    return [Slice(s.segment_index, s.speaker, s.text, s.char_start, s.char_end, s.uncertain)
            for s in segment_rows(session, doc.id)]


def document_out(session, doc, deleted=False):
    return DocumentOut(id=doc.id, meeting_id=doc.meeting_id, raw_text=doc.raw_text,
                       normalized_text=doc.normalized_text, char_count=doc.char_count, version=doc.version,
                       is_active=doc.active_meeting_id is not None, is_deleted=deleted, content_hash=doc.content_hash,
                       estimated_tokens=doc.estimated_tokens, segments=segment_rows(session, doc.id), created_at=doc.created_at)


def _insert_document(session, meeting, raw, prepared, version):
    normalized, digest, spans = prepared
    doc = MeetingDocument(meeting_id=meeting.id, active_meeting_id=meeting.id, version=version,
                          raw_text=raw, normalized_text=normalized, content_hash=digest,
                          char_count=len(normalized), estimated_tokens=(len(normalized.encode()) + 3) // 4)
    session.add(doc)
    session.flush()
    session.add_all([MeetingSegment(document_id=doc.id, **asdict(s)) for s in spans])
    return doc


def latest_job(session, mid):
    return session.scalar(select(SpeechJob).where(SpeechJob.meeting_id == mid).order_by(SpeechJob.id.desc()).limit(1))


def meeting_out(session, meeting, include_candidates=True):
    links = select(Project.id, Project.name, MeetingProject.relation_source).join(MeetingProject).where(
        MeetingProject.meeting_id == meeting.id, Project.deleted.is_(False)).order_by(Project.id)
    if not include_candidates:
        links = links.where(MeetingProject.relation_source == "confirmed")
    out = MeetingOut.model_validate(meeting)
    out.projects = [LinkedProjectSummary(**row) for row in session.execute(links).mappings()]
    out.has_active_document = session.scalar(select(MeetingDocument.id).where(
        MeetingDocument.active_meeting_id == meeting.id)) is not None
    job = latest_job(session, meeting.id)
    out.latest_speech_job_status = job.status if job else None
    if job and job.status == "transcribing" and job.lease_expires_at <= utcnow():
        out.latest_speech_job_status = "failed"
    return out


def confirm_job(job, doc, text, speaker_map):
    job.final_text, job.speaker_map_json, job.status = text, speaker_map, "confirmed"
    job.confirmed_document_id = doc.id
    job.lease_expires_at = job.attempt_id = job.error_code = job.error_message = None


def create(db, config, body):
    text = body.raw_text
    if body.speech_job_id is not None:
        text, prepared = prepare_proof(text, body.speaker_map, body.uncertain_segments, config.t1_max_chars)
    else:
        prepared = prepare(text, config.t1_max_chars) if body.input_mode == "text" else None
    with db.write() as session:
        meeting = Meeting(title=body.title, meeting_date=body.meeting_date, meeting_hour=body.meeting_hour,
                          participants=distinct_names(body.participants))
        session.add(meeting)
        session.flush()
        if body.project_id is not None:
            project_row(session, body.project_id, lock=True)
            session.add(MeetingProject(meeting_id=meeting.id, project_id=body.project_id, relation_source="candidate"))
        if prepared:
            doc = _insert_document(session, meeting, text, prepared, 1)
            if body.speech_job_id is not None:
                # 锁定草稿并在同一事务中认领，重复提交不会留下第二场会议。
                job = session.get(SpeechJob, body.speech_job_id, with_for_update=True)
                if not job:
                    raise AppError(404, 40401, "录音任务不存在")
                if job.meeting_id is not None or job.status != "pending_review":
                    raise AppError(409, 40903, "录音已关联会议或尚未完成转写")
                job.meeting_id = meeting.id
                confirm_job(job, doc, text, body.speaker_map)
        session.flush()
        return meeting_out(session, meeting)


def distinct_names(names):
    return list(dict.fromkeys(name.strip() for name in names if name.strip()))


def edit(db, mid, body):
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True)
        row = minutes_row(session, mid)
        require_unlocked(row)
        before = meeting_out(session, meeting).model_dump(mode="json")
        for key, value in body.model_dump(exclude_unset=True).items():
            setattr(meeting, key, distinct_names(value) if key == "participants" else value)
        if row and row.status == "generating":
            # 租约已过期，旧模型结果使用了编辑前的元数据。
            row.status = "saved" if row.document_id else "failed"
            clear_lock(row)
        session.flush()
        after = meeting_out(session, meeting)
        updated = after.model_dump(mode="json")
        if row and row.status == "saved" and row.summary and any(
                before[key] != updated[key] for key in ("title", "meeting_date", "meeting_hour")):
            # 只同步系统格式的两行，保留用户正文、换行与纪要修订号。
            row.summary = re.sub(r"\A会议主题：[^\r\n]*(\r?\n)会议时间：[^\r\n]*",
                                 lambda m: f"会议主题：{after.title}{m[1]}会议时间：{after.meeting_date} {after.meeting_hour}",
                                 row.summary, count=1)
        audit(session, "meeting", mid, "update_meeting", before, updated)
        return after


def list_meetings(db, q, project_id=None, include_candidates=True):
    with db.read() as session:
        query = select(Meeting).where(Meeting.deleted.is_(False))
        if project_id is not None:
            query = query.join(MeetingProject).join(Project).where(Project.id == project_id, Project.deleted.is_(False))
            if not include_candidates:
                query = query.where(MeetingProject.relation_source == "confirmed")
        if q and q.strip():
            query = query.where(Meeting.title.contains(q.strip(), autoescape=True))
        return [meeting_out(session, row, include_candidates) for row in session.scalars(query.order_by(Meeting.id.desc()))]


def get(db, mid):
    with db.read() as session:
        return meeting_out(session, meeting_row(session, mid))


def delete(db, mid):
    with db.write() as session:
        m = meeting_row(session, mid, lock=True)
        require_unlocked(minutes_row(session, mid))
        m.deleted = True
        remove_meeting(session, m)
        audit(session, "meeting", mid, "delete", {"deleted": False}, {"deleted": True})
        session.flush()
        return meeting_out(session, m)


def replace_document(db, config, mid, body):
    prepared = prepare(body.raw_text, config.t1_max_chars)
    with db.write() as session:
        m = meeting_row(session, mid, lock=True)
        return save_document(session, m, body.raw_text, prepared, body.confirm_overwrite)


def save_document(session, m, raw, prepared, confirm_overwrite):
    mid = m.id
    minutes = minutes_row(session, mid)
    require_unlocked(minutes)
    if minutes and minutes.document_id is not None and not confirm_overwrite:
        raise AppError(409, 40908, "已有保存的纪要，请确认修改原文")
    old = session.scalar(select(MeetingDocument).where(MeetingDocument.active_meeting_id == mid))
    if old:
        old.active_meeting_id = None
    session.flush()
    doc = _insert_document(session, m, raw, prepared, old.version+1 if old else 1)
    if minutes:
        minutes.needs_regenerate = True
        if minutes.status == "generating":
            # 能通过上面的互斥检查说明旧租约已过期；换原文使旧尝试立即失效。
            minutes.status = "saved" if minutes.document_id else "failed"
            clear_lock(minutes)
    audit(session, "meeting", mid, "replace_document", {"document_id": old.id, "version": old.version} if old else None,
          {"document_id": doc.id, "version": doc.version})
    invalidate(session, meeting_id=mid)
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
