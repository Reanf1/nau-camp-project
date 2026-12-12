"""会议、原文版本和审计的事务边界。"""
from dataclasses import asdict
import re

from sqlalchemy import func, or_, select, update

from app.core.errors import AppError
from app.core.trace import trace_id
from app.db.base import utcnow
from app.models import AuditLog, Meeting, MeetingDocument, MeetingSegment, Minutes
from app.models.projects import BackgroundTask, MeetingProject, Project, SpeechJob
from app.schemas.api import AuditOut, DocumentOut, LinkedProjectSummary, MeetingOut, Segment
from .project_cleanup import remove_meeting
from . import date_warnings
from .project_store import advance_minutes_revision, project_row
from .transcript import NON_SPEAKER, Slice, prepare, prepare_proof

LOCK_FIELDS = ("generation_attempt_id", "target_document_id", "source_content_hash", "base_revision_no")


def _settled_status(row):
    return "saved" if row.document_id is not None else "failed"


def effective_minutes_state(row):
    """读取不修改租约。生成中断后，有旧稿就沿用其版本，首次生成失败则没有保存版本。"""
    if not row:
        return None, 0
    status = row.status
    if status == "generating" and (not row.lease_expires_at or row.lease_expires_at <= utcnow()):
        status = _settled_status(row)
    return status, row.revision_no if status in ("saved", "generating") else 0


def clear_lock(row):
    row.status = _settled_status(row)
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


def active_doc(session, mid, *, required=True):
    doc = session.scalar(select(MeetingDocument).where(MeetingDocument.active_meeting_id == mid))
    if required and not doc:
        raise AppError(404, 40401, "会议没有生效原文")
    return doc


def require_unlocked(row):
    status, revision = effective_minutes_state(row)
    if status == "generating":
        raise AppError(409, 40902, "纪要正在生成，请稍后重试")
    return revision


def checked_versions(session, mid, body):
    """锁定会议后核对原文和纪要。首次确认录音时可能尚无生效原文。"""
    row = minutes_row(session, mid)
    revision = require_unlocked(row)
    doc = active_doc(session, mid, required=False)
    current_id = doc.id if doc else None
    if body.expected_document_id is not None and body.expected_document_id != current_id:
        raise AppError(409, 40901, "原文版本已更新", {"document_id": current_id})
    if body.expected_revision_no is not None and body.expected_revision_no != revision:
        raise AppError(409, 40901, "纪要版本已更新", {"revision_no": revision})
    return doc, row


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


def job_order():
    # 草稿可能先上传、后认领。按关联的原文版本排序，同一版本上的新上传优先于已确认稿。
    version_doc = func.coalesce(SpeechJob.confirmed_document_id, SpeechJob.base_document_id, 0)
    return version_doc.desc(), SpeechJob.confirmed_document_id.is_(None).desc(), SpeechJob.id.desc()


def meeting_jobs(mid):
    return select(SpeechJob).where(SpeechJob.meeting_id == mid).order_by(*job_order())


def latest_job(session, mid):
    return session.scalar(meeting_jobs(mid).limit(1))


def meeting_views(session, meetings, include_candidates=True):
    views = {m.id: MeetingOut.model_validate(m) for m in meetings}
    if not views:
        return []
    now = utcnow()
    docs = select(MeetingDocument.active_meeting_id).where(MeetingDocument.active_meeting_id.in_(views))
    for mid in session.scalars(docs):
        views[mid].has_active_document = True
    minutes = select(Minutes.meeting_id).where(
        Minutes.meeting_id.in_(views),
        or_(Minutes.document_id.is_not(None), (Minutes.status == "generating") & (Minutes.lease_expires_at > now)))
    for mid in session.scalars(minutes):
        views[mid].has_minutes = True
    links = select(MeetingProject.meeting_id, Project.id, Project.name, MeetingProject.relation_source).join(Project).where(
        MeetingProject.meeting_id.in_(views), Project.deleted.is_(False)).order_by(Project.id)
    if not include_candidates:
        links = links.where(MeetingProject.relation_source == "confirmed")
    for mid, pid, name, source in session.execute(links):
        views[mid].projects.append(LinkedProjectSummary(id=pid, name=name, relation_source=source))
    # 每场只取最新状态，不加载录音正文或转写分段。
    rank = func.row_number().over(partition_by=SpeechJob.meeting_id, order_by=job_order()).label("position")
    jobs = select(SpeechJob.meeting_id, SpeechJob.status, SpeechJob.lease_expires_at, rank).where(
        SpeechJob.meeting_id.in_(views)).subquery()
    for mid, status, expires, _ in session.execute(select(jobs).where(jobs.c.position == 1)):
        views[mid].latest_speech_job_status = "failed" if status == "transcribing" and expires <= now else status
    return list(views.values())


def meeting_out(session, meeting):
    return meeting_views(session, [meeting])[0]


def confirm_job(job, doc, speaker_map):
    job.final_text, job.speaker_map_json, job.status = doc.raw_text, speaker_map, "confirmed"
    job.confirmed_document_id = doc.id
    job.lease_expires_at = job.attempt_id = job.error_code = job.error_message = None


def claim_draft(session, jid, doc, speaker_map):
    """在建会或换版事务内锁定并认领草稿；失败时原文、纪要状态一起回滚。"""
    job = session.get(SpeechJob, jid, with_for_update=True)
    if not job:
        raise AppError(404, 40401, "录音任务不存在")
    if job.purpose != "meeting_audio" or job.meeting_id is not None or job.status != "pending_review":
        raise AppError(409, 40903, "录音已关联会议或尚未完成转写")
    job.meeting_id = doc.meeting_id
    confirm_job(job, doc, speaker_map or {})
    # 重试可能为同一录音留下多条队列记录，随认领一并绑定。
    session.execute(update(BackgroundTask).filter_by(task_type="speech_transcribe", speech_job_id=jid)
                    .values(meeting_id=doc.meeting_id))


def prepare_document(raw, limit, speaker_map=None, uncertain_segments=None):
    if speaker_map or uncertain_segments:
        return prepare_proof(raw, speaker_map or {}, uncertain_segments or [], limit)
    return raw, prepare(raw, limit)


def create(db, config, body):
    prepared = None
    if body.input_mode == "text":
        text, prepared = prepare_document(body.raw_text, config.t1_max_chars, body.speaker_map, body.uncertain_segments)
    with db.write() as session:
        meeting = Meeting(title=body.title, meeting_date=body.meeting_date, meeting_hour=body.meeting_hour,
                          participants=distinct_names(body.participants))
        session.add(meeting)
        session.flush()
        if body.project_id is not None:
            # 兼容旧客户端显式传入的候选项目，正式关联仍由用户确认。
            project_row(session, body.project_id, lock=True)
            session.add(MeetingProject(meeting_id=meeting.id, project_id=body.project_id, relation_source="candidate"))
        if prepared:
            doc = _insert_document(session, meeting, text, prepared, 1)
            if body.speech_job_id is not None:
                claim_draft(session, body.speech_job_id, doc, body.speaker_map)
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
        # 只比较客户端提供的原值，允许不同窗口分别修改互不相关的字段。
        fields = {"title", "meeting_date", "meeting_hour", "participants"}
        for key in fields:
            expected = getattr(body, f"expected_{key}")
            if expected is None:
                continue
            if key == "participants":
                expected = distinct_names(expected)
            elif key == "title":
                expected = expected.strip()
            if expected != getattr(meeting, key):
                raise AppError(409, 40901, "会议信息已更新，请核对最新内容后再保存", {"meeting": before})
        for key in fields & body.model_fields_set:
            value = getattr(body, key)
            setattr(meeting, key, distinct_names(value) if key == "participants" else value)
        if row and row.document_id and before["meeting_date"] != meeting.meeting_date.isoformat():
            date_warnings.refresh(session, row.id, meeting.meeting_date)
        if row and row.status == "generating":
            # 租约已过期，旧模型结果使用了编辑前的元数据。
            clear_lock(row)
        session.flush()
        after = meeting_out(session, meeting)
        updated = after.model_dump(mode="json")
        if row and row.status == "saved" and row.summary and any(
                before[key] != updated[key] for key in ("title", "meeting_date", "meeting_hour")):
            # 只替换系统抬头，正文和换行原样保留。实际写入时使旧标签页的版本失效。
            summary = re.sub(r"\A会议主题：[^\r\n]*(\r?\n)会议时间：[^\r\n]*",
                             lambda m: f"会议主题：{after.title}{m[1]}会议时间：{after.meeting_date} {after.meeting_hour}",
                             row.summary, count=1)
            if summary != row.summary:
                audit(session, "minutes", row.id, "update_summary_header",
                      {"revision_no": row.revision_no, "header": row.summary.splitlines()[:2]},
                      {"revision_no": row.revision_no + 1, "header": summary.splitlines()[:2]})
                row.summary = summary
                advance_minutes_revision(session, row)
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
        return meeting_views(session, session.scalars(query.order_by(Meeting.id.desc())), include_candidates)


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
    with db.write() as session:
        m = meeting_row(session, mid, lock=True)
        old, minutes = checked_versions(session, mid, body)
        doc = save_document(session, m, old, minutes, body.raw_text, config.t1_max_chars, body)
        if body.speech_job_id is not None:
            claim_draft(session, body.speech_job_id, doc, body.speaker_map)
        return doc


def save_document(session, m, old, minutes, raw, limit, body):
    mid = m.id
    if minutes and minutes.document_id is not None and not body.confirm_overwrite:
        raise AppError(409, 40908, "已有保存的纪要，请确认修改原文")
    raw, prepared = prepare_document(raw, limit, body.speaker_map, body.uncertain_segments)
    if old:
        old.active_meeting_id = None
    session.flush()
    doc = _insert_document(session, m, raw, prepared, old.version+1 if old else 1)
    if minutes:
        minutes.needs_regenerate = True
        if minutes.status == "generating":
            clear_lock(minutes)
    audit(session, "meeting", mid, "replace_document", {"document_id": old.id, "version": old.version} if old else None,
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
