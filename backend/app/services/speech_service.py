"""音频持久化与校对。云端调用在事务外，发布时重新核对租约。"""
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4
import wave

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import AUDIO_FORMATS, BACKEND_DIR
from app.core.errors import AppError
from app.db.base import utcnow
from app.models import MeetingDocument
from app.models.projects import SpeechJob
from app.schemas.projects import SpeechOut
from . import asr_client
from .meeting_service import latest_job, meeting_row, minutes_row, require_unlocked, save_document
from .transcript import COLON_LABEL, prepare


MIMES = dict(mp3="audio/mpeg", wav="audio/wav", m4a="audio/mp4", ogg="audio/ogg",
             flac="audio/flac", aac="audio/aac", webm="audio/webm")


def row(session, jid, lock=False):
    job = session.get(SpeechJob, jid, with_for_update=lock)
    if not job:
        raise AppError(404, 40401, "录音任务不存在")
    meeting_row(session, job.meeting_id)
    return job


def view(job):
    result = SpeechOut.model_validate(job)
    if job.status == "transcribing" and job.lease_expires_at <= utcnow():
        result.status, result.error_code, result.error_message = "failed", 50401, "转写超时，可重试"
    return result


def audio_path(config, job):
    return BACKEND_DIR / config.storage_dir / job.audio_path


def reuse(session, rid, mid, digest, name):
    job = session.scalar(select(SpeechJob).where(SpeechJob.request_id == rid))
    if job and (job.meeting_id, job.audio_sha256, job.original_name) != (mid, digest, name):
        raise AppError(409, 40906, "同一请求编号已用于其他录音")
    return view(job) if job else None


def upload(db, config, mid, rid, name, blob, duration):
    ext = Path(name).suffix.lower().lstrip(".")
    if ext not in AUDIO_FORMATS:
        raise AppError(415, 41500, "不支持的音频格式")
    if not blob or len(name) > 255:
        raise AppError(422, 42200, "录音为空或文件名过长")
    if len(blob) > config.max_audio_upload_mb * 1024**2:
        raise AppError(413, 41300, "录音超过上传上限")
    if ext == "wav":
        try:
            with wave.open(BytesIO(blob)) as wav:
                duration = max(duration or 0, wav.getnframes() / wav.getframerate())
        except (wave.Error, EOFError):
            pass  # 其他 WAV 编码交由转写服务解析。
    if duration is not None and duration > config.max_audio_duration_seconds:
        raise AppError(413, 41300, "录音超过时长上限")
    digest = sha256(blob).hexdigest()
    path = None
    try:
        with db.write() as session:
            meeting_row(session, mid, lock=True)
            existing = reuse(session, rid, mid, digest, name)
            if existing:
                return existing
            require_unlocked(minutes_row(session, mid))
            did = session.scalar(select(MeetingDocument.id).where(MeetingDocument.active_meeting_id == mid))
            job = SpeechJob(meeting_id=mid, base_document_id=did, request_id=rid, original_name=name,
                            audio_sha256=digest, mime_type=MIMES[ext], file_size=len(blob),
                            provider="mock" if config.asr_mode == "mock" else config.asr_provider)
            session.add(job)
            session.flush()
            job.audio_path = f"audio/{mid}/{job.id}.{ext}"
            path = audio_path(config, job)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(blob)
            jid = job.id
    except IntegrityError:
        # 不同会议可能同时占用同一全局请求编号，由唯一键仲裁。
        if path:
            path.unlink(missing_ok=True)
        with db.read() as session:
            existing = reuse(session, rid, mid, digest, name)
            if existing:
                return existing
        raise
    except Exception:
        if path:
            path.unlink(missing_ok=True)
        raise
    return transcribe(db, config, jid)


def transcribe(db, config, jid):
    with db.write() as session:
        job = row(session, jid, lock=True)
        state = view(job).status
        if state == "transcribing":
            raise AppError(409, 40902, "正在转写")
        if state in ("pending_review", "confirmed"):
            return view(job)
        attempt = str(uuid4())
        job.attempt_id, job.status = attempt, "transcribing"
        job.lease_expires_at = utcnow() + timedelta(seconds=config.asr_timeout_seconds)
        job.error_code = job.error_message = None
        path, mime = audio_path(config, job), job.mime_type
    error = None
    try:
        text, turns = asr_client.transcribe(config, path, mime)
    except AppError as exc:
        error = exc
    except OSError:
        error = AppError(502, 50202, "录音文件读取失败")
    with db.write() as session:
        job = row(session, jid, lock=True)
        if job.attempt_id != attempt or job.status != "transcribing":
            raise AppError(409, 40903, "旧转写结果已失效", {"job_id": jid})
        if job.lease_expires_at <= utcnow():
            error = AppError(504, 50401, "转写超时")
        job.attempt_id = job.lease_expires_at = None
        if error:
            job.status, job.error_code, job.error_message = "failed", error.code, error.message
        else:
            job.raw_text, job.raw_segments_json, job.status = text, turns, "pending_review"
        session.flush()
        result = view(job)
    if error:
        raise AppError(error.http_status, error.code, error.message, {"job_id": jid})
    return result


def confirm(db, config, mid, jid, body):
    lines = []
    for line in body.final_text.splitlines():
        line = line.strip()
        prefix = COLON_LABEL.match(line)
        if prefix and prefix["speaker"] in body.speaker_map:
            line = body.speaker_map[prefix["speaker"]] + "：" + line[prefix.end():]
        lines.append(line)
    text = "\n".join(lines)
    normalized, digest, spans = prepare(text, config.t1_max_chars)
    uncertain = set(body.uncertain_segments)
    if uncertain - {s.segment_index for s in spans}:
        raise AppError(422, 42213, "存疑段号不属于校对后的原文")
    spans = [replace(s, uncertain=s.segment_index in uncertain) for s in spans]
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
        doc = save_document(session, meeting, text, (normalized, digest, spans), body.confirm_overwrite)
        job.final_text, job.speaker_map_json, job.status = text, body.speaker_map, "confirmed"
        job.confirmed_document_id = doc.id
        job.lease_expires_at = job.attempt_id = job.error_code = job.error_message = None
        return doc
