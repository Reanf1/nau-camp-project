"""音频持久化与校对。云端调用在事务外，发布时重新核对租约。"""
import re
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import AUDIO_FORMATS, BACKEND_DIR
from app.core.errors import AppError
from app.db.base import utcnow
from app.models import MeetingDocument
from app.models.projects import BackgroundTask, SpeechJob
from app.schemas.projects import BackgroundTaskOut, SpeechOut
from .materials import topic
from .audio_file import check_audio
from .background import detail as task_detail, new_task
from . import asr_client
from .meeting_service import latest_job, meeting_row, minutes_row, require_unlocked, save_document, confirm_job


MIMES = dict(mp3="audio/mpeg", wav="audio/wav", m4a="audio/mp4", ogg="audio/ogg",
             flac="audio/flac", aac="audio/aac", webm="audio/webm")


def row(session, jid, lock=False):
    job = session.get(SpeechJob, jid, with_for_update=lock)
    if not job:
        raise AppError(404, 40401, "录音任务不存在")
    if job.meeting_id is not None:
        meeting_row(session, job.meeting_id)
    return job


def question_text(text):
    # 仅去掉行首的编号声学标签，句内提到的说话人、真实署名及时间均保留。
    return re.sub(r"^[ \t]*(?:说话人|speaker)[ \t]*[0-9]+[ \t]*[：:][ \t]*", "", text, flags=re.I | re.M).strip()


def view(job):
    result = SpeechOut.model_validate(job)
    if job.purpose == "topic_question" and result.raw_text:
        result.raw_text = question_text(result.raw_text)
    if job.status == "transcribing" and job.lease_expires_at <= utcnow():
        result.status, result.error_code, result.error_message = "failed", 50401, "转写超时，可重试"
    return result


def audio_path(config, job):
    return BACKEND_DIR / config.storage_dir / job.audio_path


def reuse(session, rid, mid, digest, name, topic_id):
    job = session.scalar(select(SpeechJob).where(SpeechJob.request_id == rid))
    if job and (job.meeting_id, job.audio_sha256, job.original_name, job.topic_id) != (mid, digest, name, topic_id):
        raise AppError(409, 40906, "同一请求编号已用于其他录音")
    return view(job) if job else None


def upload(db, config, mid, rid, name, blob, duration, queue=None, *, topic_id=None):
    ext = Path(name).suffix.lower().lstrip(".")
    if ext not in AUDIO_FORMATS:
        raise AppError(415, 41500, "不支持的音频格式")
    if not blob or len(name) > 255:
        raise AppError(422, 42200, "录音为空或文件名过长")
    if len(blob) > config.max_audio_upload_mb * 1024**2:
        raise AppError(413, 41300, "录音超过上传上限")
    check_audio(BytesIO(blob), ext, len(blob), config.max_audio_duration_seconds)
    if duration is not None and duration > config.max_audio_duration_seconds:
        raise AppError(413, 41300, "录音超过时长上限")
    digest = sha256(blob).hexdigest()
    path = None
    try:
        with db.write() as session:
            if topic_id is not None:
                topic(session, topic_id, lock=True)
            if mid is not None:
                meeting_row(session, mid, lock=True)
            existing = reuse(session, rid, mid, digest, name, topic_id)
            if existing:
                return replay_upload(session, existing, queue)
            did = None
            if mid is not None:
                require_unlocked(minutes_row(session, mid))
                did = session.scalar(select(MeetingDocument.id).where(MeetingDocument.active_meeting_id == mid))
            asr_client.require_available(config)
            job = SpeechJob(topic_id=topic_id, purpose="topic_question" if topic_id is not None else "meeting_audio", meeting_id=mid, base_document_id=did, request_id=rid, original_name=name,
                            audio_sha256=digest, mime_type=MIMES[ext], file_size=len(blob),
                            provider="mock" if config.asr_mode == "mock" else config.asr_provider)
            session.add(job)
            session.flush()
            folder = f"topics/{topic_id}" if topic_id is not None else (mid if mid is not None else "drafts")
            job.audio_path = f"audio/{folder}/{job.id}.{ext}"
            path = audio_path(config, job)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(blob)
            prepared = prepare_transcription(session, config, job, queue)
    except IntegrityError:
        # 不同会议可能同时占用同一全局请求编号，由唯一键仲裁。
        if path:
            path.unlink(missing_ok=True)
        with db.write() as session:
            existing = reuse(session, rid, mid, digest, name, topic_id)
            if existing:
                return replay_upload(session, existing, queue)
        raise
    except Exception:
        if path:
            path.unlink(missing_ok=True)
        raise
    return execute_transcription(db, config, prepared, queue)


def replay_upload(session, job, queue):
    if queue is None:
        return job
    task_id = session.scalar(select(BackgroundTask.id).filter_by(speech_job_id=job.id)
                             .order_by(BackgroundTask.id.desc()).limit(1))
    if task_id:
        return task_detail(session, task_id, BackgroundTaskOut)
    if job.status == "transcribing":
        raise AppError(409, 40902, "正在转写")
    cached = new_task(session, "speech_transcribe", "录音转写 · " + job.original_name,
                      mid=job.meeting_id, jid=job.id, result=job)
    if job.status == "failed":
        record = session.get(BackgroundTask, cached.id)
        record.status, record.error_message, record.progress_text = "failed", job.error_message, "处理失败"
        record.result, record.progress_current = None, 0
        session.flush()
        return task_detail(session, record.id, BackgroundTaskOut)
    return cached


def prepare_transcription(session, config, job, queue):
    state = view(job).status
    if state == "transcribing":
        raise AppError(409, 40902, "正在转写")
    if state in ("pending_review", "confirmed"):
        result = view(job)
        return (new_task(session, "speech_transcribe", "录音转写 · " + job.original_name,
                         mid=job.meeting_id, jid=job.id, result=result) if queue else result), None
    attempt = str(uuid4())
    job.attempt_id, job.status = attempt, "transcribing"
    job.lease_expires_at = datetime.max.replace(microsecond=0) if queue else utcnow() + timedelta(seconds=config.asr_timeout_seconds)
    job.error_code = job.error_message = None
    task = new_task(session, "speech_transcribe", "录音转写 · " + job.original_name,
                    mid=job.meeting_id, jid=job.id, attempt=attempt) if queue else None
    return task, (job.id, attempt, audio_path(config, job), job.mime_type)


def transcribe(db, config, jid, queue=None):
    with db.write() as session:
        job = row(session, jid, lock=True)
        if view(job).status in ("uploaded", "failed"):
            path = audio_path(config, job)
            if not path.is_file():
                raise AppError(404, 40401, "录音文件不存在")
            with path.open("rb") as stream:
                check_audio(stream, path.suffix[1:], path.stat().st_size, config.max_audio_duration_seconds)
            asr_client.require_available(config)
        prepared = prepare_transcription(session, config, job, queue)
    return execute_transcription(db, config, prepared, queue)


def execute_transcription(db, config, prepared, queue):
    task, arguments = prepared
    if arguments is None:
        return task
    if queue:
        return queue.dispatch(task, lambda: finish_transcription(db, config, *arguments))
    return finish_transcription(db, config, *arguments)


def finish_transcription(db, config, jid, attempt, path, mime):
    error = None
    try:
        text, turns = asr_client.transcribe(config, path, mime)
    except AppError as exc:
        error = exc
    except Exception:
        error = AppError(502, 50202, "录音读取或转写失败")
    with db.write() as session:
        job = row(session, jid, lock=True)
        if job.attempt_id != attempt or job.status != "transcribing":
            raise AppError(409, 40903, "旧转写结果已失效", {"job_id": jid})
        if job.lease_expires_at <= utcnow():
            error = AppError(504, 50401, "转写超时")
        job.attempt_id = job.lease_expires_at = None
        if not error and job.purpose == "topic_question":
            text = question_text(text)
            if not text:
                error = AppError(502, 50202, "转写未识别出问题正文")
        if error:
            job.status, job.error_code, job.error_message = "failed", error.code, error.message
        else:
            job.raw_text = text
            job.raw_segments_json, job.status = turns, "pending_review"
        session.flush()
        result = view(job)
    if error:
        raise AppError(error.http_status, error.code, error.message, {"job_id": jid})
    return result


def confirm(db, config, mid, jid, body):
    # 已建会议的确认接口延续原有的逐行去空白与换行规则。
    raw = "\n".join(line.strip() for line in body.final_text.splitlines())
    with db.write() as session:
        meeting = meeting_row(session, mid, lock=True)
        job = row(session, jid, lock=True)
        if job.meeting_id != mid:
            raise AppError(404, 40401, "此会议没有该录音")
        did = session.scalar(select(MeetingDocument.id).where(MeetingDocument.active_meeting_id == mid))
        if latest_job(session, mid).id != jid:
            raise AppError(409, 40903, "会议已有更新的录音")
        if did != (job.confirmed_document_id or job.base_document_id) and not body.confirm_overwrite:
            raise AppError(409, 40908, "原文版本已变化，请确认覆盖")
        doc = save_document(session, meeting, raw, config.t1_max_chars, body.confirm_overwrite,
                            body.speaker_map, body.uncertain_segments)
        confirm_job(job, doc, body.speaker_map)
        return doc
