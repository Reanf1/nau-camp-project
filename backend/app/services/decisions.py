"""主题锁串行化材料变动与答案发布；外部模型调用期间释放所有数据库锁。"""

from contextvars import copy_context
from datetime import timedelta
from hashlib import sha256

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import IdempotencyRecord
from app.models.decisions import DecisionAnswer, DecisionTopic
from app.models.projects import SpeechJob
from app.schemas.decisions import DecisionAnswerOut, DecisionProgress
from sqlalchemy import select

from . import decision_model as model
from . import materials


def answer(s, aid):
    row = s.get(DecisionAnswer, aid)
    if not row:
        raise AppError(404, 40401, "分析记录不存在")
    return DecisionAnswerOut.model_validate(row)


def record(s, tid, rid):
    return s.scalar(
        select(IdempotencyRecord).filter_by(scope=f"decision_qa:{tid}", request_id=rid).with_for_update()
    )


def fail(row, error):
    row.status, row.stage, row.lease_expires_at = "failed", None, None
    row.response_status = error.http_status
    row.response_body_json = dict(error_code=error.code, error_message=error.message)


def expire(row):
    if row.status == "processing" and row.lease_expires_at <= utcnow():
        fail(row, AppError(504, 50401, "研判已超时，请使用新请求编号重新发起"))


def state(row):
    return DecisionProgress(
        request_id=row.request_id,
        status=row.status,
        stage=row.stage or row.status,
        **{k: (row.response_body_json or {}).get(k) for k in ("answer_id", "error_code", "error_message")},
    )


def failed_error(row):
    return AppError(
        row.response_status, row.response_body_json["error_code"], row.response_body_json["error_message"]
    )


def progress(db, tid, rid):
    with db.write() as s:
        materials.topic(s, tid, lock=True)
        row = record(s, tid, rid)
        if not row:
            raise AppError(404, 40401, "请求记录不存在")
        expire(row)
        return state(row)


def checkpoint(db, tid, rid, stage):
    with db.write() as s:
        row = record(s, tid, rid)
        expire(row)
        if row.status == "processing":
            row.stage = stage
            return (row.lease_expires_at - utcnow()).total_seconds()
        error = failed_error(row)
    raise error


def submit(db, cfg, tid, body, pool=None):
    rid = body.request_id
    digest = sha256(body.model_dump_json().encode()).hexdigest()
    with db.write() as s:
        owner = materials.topic(s, tid, lock=True)
        row = record(s, tid, rid)
        if row:
            expire(row)
            if row.request_hash != digest:
                error = AppError(409, 40906, "同一请求编号的问题或语音参数已变化")
            elif row.status == "succeeded":
                return state(row) if pool else answer(s, row.response_body_json["answer_id"])
            else:
                error = (
                    failed_error(row) if row.status == "failed" else AppError(409, 40902, "相同请求正在处理")
                )
        else:
            error = None
            row = IdempotencyRecord(
                scope=f"decision_qa:{tid}",
                request_id=rid,
                request_hash=digest,
                status="processing",
                stage="preparing",
                lease_expires_at=utcnow() + timedelta(seconds=120),
            )
            s.add(row)
            try:
                docs, texts, snapshot = [], {}, []
                active = list(s.scalars(materials.active(tid).order_by(materials.TopicMaterial.id)))
                if not 3 <= len(active) <= 5:
                    raise AppError(422, 42211, "分析需要三至五份有效材料")
                raw_size = len(model.PROMPT) + len(body.question_text)
                for m in active:
                    r = materials.revision(s, m.id, m.current_version, metadata_only=True)
                    raw_size += r.char_count
                    # 超长原文在加载分句 JSON 前即可拒绝；通过后仍精算完整提示长度。
                    if raw_size > cfg.t3_max_context_chars:
                        raise AppError(413, 41300, "问题与完整材料超过研判长度上限，请精简材料")
                    info = dict(
                        material_id=m.id,
                        material_revision_id=r.id,
                        version=r.version,
                        title=r.title,
                        kind=r.kind,
                    )
                    snapshot.append(info)
                    docs.append({**info, "segments": r.segments_json})
                    texts[r.id] = (m.id, r.normalized_text, r.segments_json)
                content = model.payload(body.question_text, docs)
                if len(content) + len(model.PROMPT) > cfg.t3_max_context_chars:
                    raise AppError(413, 41300, "问题与完整材料超过研判长度上限，请精简材料")
                if body.speech_job_id is not None:
                    job = s.get(SpeechJob, body.speech_job_id, with_for_update=True)
                    if (
                        not job
                        or job.topic_id != tid
                        or job.purpose != "topic_question"
                        or job.status not in ("pending_review", "confirmed")
                    ):
                        raise AppError(422, 42200, "录音不属于此主题或尚不可确认")
                    job.final_text, job.status = body.question_text, "confirmed"
                token = owner.material_set_revision
            except AppError as exc:
                fail(row, exc)
                error = exc
            initial = state(row)
    if error:
        raise error

    def run():
        try:
            remaining = checkpoint(db, tid, rid, "calling_llm")
            raw = model.call(db, cfg, tid, body.question_text, docs, content, remaining)
            checkpoint(db, tid, rid, "verifying")
            status, result = model.verify(raw, texts)
            with db.write() as s:
                owner = s.get(DecisionTopic, tid, with_for_update=True)
                row = record(s, tid, rid)
                expire(row)
                if row.status == "failed":
                    error = failed_error(row)
                elif owner.deleted or owner.material_set_revision != token:
                    error = AppError(409, 40904, "材料已更新，请使用最新材料重新分析")
                    fail(row, error)
                else:
                    saved = DecisionAnswer(
                        topic_id=tid,
                        request_id=rid,
                        speech_job_id=body.speech_job_id,
                        question_text=body.question_text,
                        material_set_revision=token,
                        material_snapshot_json=snapshot,
                        result_json=result.model_dump(),
                        judgment_status=status,
                        model_name="mock"
                        if cfg.llm_mode == "mock"
                        else cfg.llm_decision_model or cfg.llm_model,
                        prompt_version=model.VERSION,
                    )
                    s.add(saved)
                    s.flush()
                    row.status, row.stage, row.lease_expires_at = "succeeded", None, None
                    row.response_status, row.response_body_json = 200, {"answer_id": saved.id}
                    return DecisionAnswerOut.model_validate(saved)
            raise error
        except Exception as exc:
            error = exc if isinstance(exc, AppError) else AppError(500, 50000, "分析未能完成")
            with db.write() as s:
                row = record(s, tid, rid)
                expire(row)
                if row.status == "processing":
                    fail(row, error)
                elif row.status == "failed":
                    error = failed_error(row)
            raise error

    if pool is None:
        return run()
    try:
        pool.submit(copy_context().run, run)
    except RuntimeError:
        with db.write() as s:
            fail(record(s, tid, rid), AppError(503, 50301, "后台服务已停止"))
        raise AppError(503, 50301, "后台服务已停止")
    return initial
