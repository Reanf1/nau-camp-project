"""持久化任务状态，线程只在业务事务提交后开始执行。"""

from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, copy_context
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import defer

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import Meeting, Minutes
from app.models.projects import BackgroundTask, MeetingSuggestionLease, SpeechJob
from app.schemas.projects import BackgroundTaskDetail, BackgroundTaskOut, BackgroundTasksOut

ACTIVE = ("queued", "running")
INTERRUPTED = "服务已重启，任务已中断，请重新发起"
batch_progress = ContextVar("batch_progress", default=None)


def new_task(session, kind, title, *, mid=None, jid=None, attempt=None, result=None):
    now = utcnow()
    row = BackgroundTask(
        task_type=kind,
        title=title,
        meeting_id=mid,
        speech_job_id=jid,
        attempt_id=attempt,
        status="queued" if result is None else "succeeded",
        progress_text="等待处理" if result is None else "已完成",
    )
    if result is not None:
        row.result = result.model_dump(mode="json")
        row.started_at = row.finished_at = now
        row.progress_current = row.progress_total = 1
    session.add(row)
    session.flush()
    if jid is not None and mid is not None:
        return detail(session, row.id, BackgroundTaskOut)
    return BackgroundTaskOut.model_validate(row)


def _task_query(schema):
    # 旧队列可能只存了录音 ID。与录音的当前会议联查，同时取得改名后的标题。
    query = (
        select(BackgroundTask, Meeting.id, Meeting.title)
        .outerjoin(SpeechJob, SpeechJob.id == BackgroundTask.speech_job_id)
        .outerjoin(Meeting, Meeting.id == SpeechJob.meeting_id)
    )
    return query.options(defer(BackgroundTask.result)) if schema is BackgroundTaskOut else query


def _task_out(row, schema):
    task, mid, meeting_title = row
    out = schema.model_validate(task)
    if task.task_type == "speech_transcribe" and mid is not None:
        out.meeting_id = mid
        out.title = "录音转写 · " + meeting_title
    return out


def task_list(session, limit):
    base = _task_query(BackgroundTaskOut).order_by(BackgroundTask.id.desc())
    active = session.execute(base.where(BackgroundTask.status.in_(ACTIVE))).all()
    recent = session.execute(
        base.where(BackgroundTask.status.not_in(ACTIVE)).limit(max(0, limit - len(active)))
    )
    return BackgroundTasksOut(
        active_count=len(active), tasks=[_task_out(row, BackgroundTaskOut) for row in (*active, *recent)]
    )


def detail(session, tid, schema=BackgroundTaskDetail):
    row = session.execute(_task_query(schema).where(BackgroundTask.id == tid)).one_or_none()
    if row is None:
        raise AppError(404, 40401, "后台任务不存在")
    return _task_out(row, schema)


class TaskQueue:
    def __init__(self, db, config):
        self.config = config
        self.db = db
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="meeting-job")

    def recover(self):
        with self.db.write() as session:
            for task in session.scalars(
                select(BackgroundTask).where(BackgroundTask.status.in_(ACTIVE)).with_for_update()
            ):
                self.interrupt(session, task, INTERRUPTED)
            # 服务重启也会中止上次进程正在同步执行的归属识别。
            session.execute(delete(MeetingSuggestionLease))

    @staticmethod
    def interrupt(session, task, message):
        from .meeting_service import clear_lock

        task.status, task.error_message, task.progress_text = "failed", message, "已中断"
        task.finished_at = utcnow()
        # 只释放本次尝试取得的租约，已经接手的新任务继续处理。
        if task.task_type == "minutes_generate" and task.attempt_id:
            row = session.scalar(
                select(Minutes)
                .filter_by(meeting_id=task.meeting_id, generation_attempt_id=task.attempt_id)
                .with_for_update()
            )
            if row:
                row.status = "saved" if row.document_id else "failed"
                row.last_generation_error = message
                clear_lock(row)
        elif task.task_type == "allocation_suggest":
            session.execute(
                delete(MeetingSuggestionLease).filter_by(meeting_id=task.meeting_id, attempt_id=task.attempt_id)
            )
        elif task.task_type == "speech_transcribe" and task.attempt_id:
            job = session.get(SpeechJob, task.speech_job_id, with_for_update=True)
            if job and job.attempt_id == task.attempt_id:
                job.status, job.error_code, job.error_message = "failed", 50301, message
                job.attempt_id = job.lease_expires_at = None

    def dispatch(self, task, work):
        try:
            self.pool.submit(copy_context().run, self._run, task, work)
        except RuntimeError:
            # 关闭服务时若线程池已停止接单，仍可通过已落库的任务编号查询结果。
            with self.db.write() as session:
                row = session.get(BackgroundTask, task.id, with_for_update=True)
                self.interrupt(session, row, "后台服务已停止，请重新发起")
                session.flush()
                return detail(session, row.id, BackgroundTaskOut)
        return task

    def _start(self, task):
        with self.db.write() as session:
            row = session.get(BackgroundTask, task.id, with_for_update=True)
            if row.status != "queued":
                return False
            row.status, row.started_at = "running", utcnow()
            row.progress_text = {
                "speech_transcribe": "正在转写",
                "minutes_generate": "正在生成纪要",
                "allocation_suggest": "正在识别归属建议",
            }[task.task_type]
            # 等待线程的时间与模型超时分开计算，开始执行时才设置实际租约。
            if task.task_type == "minutes_generate":
                minutes = session.scalar(
                    select(Minutes)
                    .filter_by(meeting_id=task.meeting_id, generation_attempt_id=row.attempt_id)
                    .with_for_update()
                )
                if not minutes:
                    self.interrupt(session, row, "本次纪要生成已失效")
                    return False
                minutes.lease_expires_at = utcnow() + timedelta(seconds=self.config.llm_total_timeout_seconds + 30)
            elif task.task_type == "speech_transcribe":
                job = session.get(SpeechJob, task.speech_job_id, with_for_update=True)
                if not job or job.attempt_id != row.attempt_id:
                    self.interrupt(session, row, "本次录音转写已失效")
                    return False
                job.lease_expires_at = utcnow() + timedelta(seconds=self.config.asr_timeout_seconds)
        return True

    def _run(self, task, work):
        def progress(current, total):
            with self.db.write() as session:
                row = session.get(BackgroundTask, task.id, with_for_update=True)
                if row.status != "running":
                    raise AppError(409, 40903, "后台任务已中断")
                row.progress_current, row.progress_total = current, total
                row.progress_text = f"第 {current}/{total} 段"

        token = batch_progress.set(progress)
        try:
            if not self._start(task):
                return
            result = work().model_dump(mode="json")
        except Exception as exc:
            message = exc.message if isinstance(exc, AppError) else "处理失败，请重新发起"
            with self.db.write() as session:
                row = session.get(BackgroundTask, task.id, with_for_update=True)
                if row.status in ACTIVE:
                    self.interrupt(session, row, message)
                    row.progress_text = "处理失败"
        else:
            with self.db.write() as session:
                row = session.get(BackgroundTask, task.id, with_for_update=True)
                if row.status == "running":
                    row.result, row.finished_at = result, utcnow()
                    row.status, row.progress_text = "succeeded", "已完成"
                    row.progress_current = row.progress_total = row.progress_total or 1
        finally:
            batch_progress.reset(token)
