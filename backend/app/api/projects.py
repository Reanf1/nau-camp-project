"""阶段二接口，只暴露前端所需的可编辑字段和历史快照。"""
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from app.api.routes import error_responses
from app.core.errors import AppError, ok
from app.models.projects import MeetingProject, Project
from app.schemas.api import DocumentOut, Envelope
from app.schemas.projects import (
    BackgroundTaskOut, BackgroundTaskDetail, BackgroundTasksOut, TaskEdit, ConclusionEdit, StaleResolution,
    AllocationConfirm, AllocationsOut, ConclusionOut, ConclusionPayload, EventOut, LinkMeeting,
    ProjectCreate, ProjectDetail, ProjectEdit, ProjectOut, ProjectProgress, RequestId,
    SpeechConfirm, SpeechOut, TaskOut, TaskPayload,
)
from app.services import background as background_tasks, stale_items, allocation_service, meeting_progress, project_cleanup, project_ledger as ledger, project_store, speech_service
from app.services.meeting_service import meeting_jobs, meeting_row

audio_content = {mime: {"schema": {"type": "string", "format": "binary"}} for mime in speech_service.MIMES.values()}
router = APIRouter(prefix="/api/v1", responses=error_responses)


@router.post("/meetings/{meeting_id}/audio", response_model=Envelope[SpeechOut | BackgroundTaskOut])
async def upload(request: Request, meeting_id: int, file: Annotated[UploadFile, File()], request_id: Annotated[RequestId, Form()],
                 duration_seconds: Annotated[float | None, Form(ge=0, allow_inf_nan=False)] = None, background: bool = False):
    return await upload_recording(request, meeting_id, file, request_id, duration_seconds, background)


@router.post("/speech/transcribe", response_model=Envelope[SpeechOut | BackgroundTaskOut])
async def draft_audio(request: Request, file: Annotated[UploadFile, File()], request_id: Annotated[RequestId, Form()],
                      duration_seconds: Annotated[float | None, Form(ge=0, allow_inf_nan=False)] = None, background: bool = False):
    return await upload_recording(request, None, file, request_id, duration_seconds, background)


async def upload_recording(request, meeting_id, file, request_id, duration_seconds, background):
    config = request.app.state.settings
    blob = await file.read(config.max_audio_upload_mb * 1024**2 + 1)
    return ok(await run_in_threadpool(speech_service.upload, request.app.state.db, config, meeting_id, request_id,
                                      file.filename or "", blob, duration_seconds, request.app.state.queue if background else None))


@router.get("/meetings/{meeting_id}/audio/jobs", response_model=Envelope[list[SpeechOut]])
def jobs(request: Request, meeting_id: int):
    with request.app.state.db.read() as session:
        meeting_row(session, meeting_id)
        rows = session.scalars(meeting_jobs(meeting_id))
        return ok([speech_service.view(job) for job in rows])


@router.get("/speech/jobs/{job_id}", response_model=Envelope[SpeechOut])
def job(request: Request, job_id: int):
    with request.app.state.db.read() as session:
        return ok(speech_service.view(speech_service.row(session, job_id)))


@router.get("/speech/jobs/{job_id}/audio", response_class=FileResponse,
            openapi_extra={"parameters": [{"name": "Range", "in": "header", "schema": {"type": "string"}}]},
            responses={200: {"description": "完整音频", "content": audio_content},
                       206: {"description": "音频字节范围", "content": audio_content},
                       400: {"description": "无效的 Range 请求头"},
                       416: {"description": "请求范围超出音频长度"}})
def playback(request: Request, job_id: int):
    with request.app.state.db.read() as session:
        job = speech_service.row(session, job_id)
        path = speech_service.audio_path(request.app.state.settings, job)
        if not path.is_file():
            raise AppError(404, 40401, "录音文件不存在")
        return FileResponse(path, media_type=job.mime_type)


@router.post("/speech/jobs/{job_id}:transcribe", response_model=Envelope[SpeechOut | BackgroundTaskOut])
def transcribe(request: Request, job_id: int, background: bool = False):
    return ok(speech_service.transcribe(request.app.state.db, request.app.state.settings, job_id, request.app.state.queue if background else None))


@router.post("/speech/jobs/{job_id}:confirm", response_model=Envelope[DocumentOut])
def confirm_job(request: Request, job_id: int, body: SpeechConfirm):
    with request.app.state.db.read() as session:
        mid = speech_service.row(session, job_id).meeting_id
    if mid is None:
        raise AppError(409, 40903, "请先将录音关联到会议")
    return ok(speech_service.confirm(request.app.state.db, request.app.state.settings, mid, job_id, body))


@router.post("/meetings/{meeting_id}/audio/{job_id}:confirm", response_model=Envelope[DocumentOut])
def confirm_audio(request: Request, meeting_id: int, job_id: int, body: SpeechConfirm):
    return ok(speech_service.confirm(request.app.state.db, request.app.state.settings, meeting_id, job_id, body))


@router.post("/projects", response_model=Envelope[ProjectOut])
def create_project(request: Request, body: ProjectCreate):
    with request.app.state.db.write() as session:
        project_store.check_project_names(session, [body.name])
        project = Project(**body.model_dump())
        session.add(project)
        session.flush()
        return ok(ProjectOut.model_validate(project))


@router.get("/projects", response_model=Envelope[list[ProjectOut]])
def projects(request: Request):
    with request.app.state.db.read() as session:
        return ok([ProjectOut.model_validate(p) for p in session.scalars(
            select(Project).filter_by(deleted=False).order_by(Project.id.desc()))])


@router.get("/projects/{project_id}", response_model=Envelope[ProjectDetail])
def project(request: Request, project_id: int):
    with request.app.state.db.read() as session:
        return ok(project_store.detail(session, project_store.project_row(session, project_id)))


@router.patch("/projects/{project_id}", response_model=Envelope[ProjectOut])
def edit_project(request: Request, project_id: int, body: ProjectEdit):
    with request.app.state.db.write() as session:
        if body.name is not None:
            project_store.check_project_names(session, [body.name], exclude_id=project_id)
        project = project_store.project_row(session, project_id, lock=True)
        for k, v in body.model_dump(exclude_unset=True).items():
            setattr(project, k, v)
        session.flush()
        return ok(ProjectOut.model_validate(project))


@router.delete("/projects/{project_id}", response_model=Envelope[ProjectOut])
def delete_project(request: Request, project_id: int):
    return ok(project_store.soft_delete(request.app.state.db, project_id))


def entities(request, pid, kind):
    with request.app.state.db.read() as session:
        project_store.project_row(session, pid)
        return ok(ledger.list_entities(session, pid, kind))


@router.get("/projects/{project_id}/tasks", response_model=Envelope[list[TaskOut]])
def tasks(request: Request, project_id: int):
    return entities(request, project_id, "task")


@router.get("/projects/{project_id}/conclusions", response_model=Envelope[list[ConclusionOut]])
def conclusions(request: Request, project_id: int):
    return entities(request,project_id,"conclusion")


def edit_entity(request, pid, kind, eid, payload, deleting=False):
    with request.app.state.db.write() as session:
        project = project_store.project_row(session,pid,lock=True)
        expected = getattr(payload, "expected_revision", None)
        target = (ledger.get_entity(session, project, kind, eid, allow_deleted=expected is not None)
                  if eid is not None else None)
        if expected is not None and expected != target.revision_no:
            raise AppError(409, 40901, "该条目已被他人更新，请刷新最新内容后再修改")
        if target is not None and target.deleted:
            raise AppError(404, 40401, "该项目中找不到对应条目")
        fields = payload.model_dump(mode="json", exclude_unset=True, exclude={"expected_revision"}) if payload else {}
        entity, _ = ledger.write(session, project, kind, target, fields, deleting=deleting)
        project.state_revision += 1
        return ok(ledger.public(session,kind,entity))


@router.post("/projects/{project_id}/tasks", response_model=Envelope[TaskOut])
def create_task(request: Request, project_id: int, body: TaskPayload):
    return edit_entity(request,project_id,"task",None,body)


@router.patch("/projects/{project_id}/tasks/{task_id}", response_model=Envelope[TaskOut])
def edit_task(request: Request, project_id: int, task_id: int, body: TaskEdit):
    return edit_entity(request,project_id,"task",task_id,body)


@router.delete("/projects/{project_id}/tasks/{task_id}", response_model=Envelope[TaskOut])
def delete_task(request: Request, project_id: int, task_id: int):
    return edit_entity(request,project_id,"task",task_id,None,True)


@router.post("/projects/{project_id}/conclusions", response_model=Envelope[ConclusionOut])
def create_conclusion(request: Request, project_id: int, body: ConclusionPayload):
    return edit_entity(request,project_id,"conclusion",None,body)


@router.patch("/projects/{project_id}/conclusions/{conclusion_id}", response_model=Envelope[ConclusionOut])
def edit_conclusion(request: Request, project_id: int, conclusion_id: int, body: ConclusionEdit):
    return edit_entity(request,project_id,"conclusion",conclusion_id,body)


@router.delete("/projects/{project_id}/conclusions/{conclusion_id}", response_model=Envelope[ConclusionOut])
def delete_conclusion(request: Request, project_id: int, conclusion_id: int):
    return edit_entity(request,project_id,"conclusion",conclusion_id,None,True)


@router.post("/projects/{project_id}/meetings", response_model=Envelope[ProjectDetail])
def add_meeting(request: Request, project_id: int, body: LinkMeeting):
    with request.app.state.db.write() as session:
        meeting = meeting_row(session,body.meeting_id,lock=True)
        project = project_store.project_row(session,project_id,lock=True)
        if ledger.link(session,project,meeting,"manual"):
            project.state_revision += 1
            meeting.allocation_revision += 1
        return ok(project_store.detail(session,project))


@router.delete("/projects/{project_id}/meetings/{meeting_id}", response_model=Envelope[ProjectDetail])
def remove_meeting(request: Request, project_id: int, meeting_id: int):
    with request.app.state.db.write() as session:
        meeting = meeting_row(session,meeting_id,lock=True)
        project = project_store.project_row(session,project_id,lock=True)
        if not session.scalar(select(MeetingProject.id).filter_by(project_id=project_id,meeting_id=meeting_id)):
            raise AppError(404,40401,"此会议未关联该项目")
        project_cleanup.unlink(session,project,meeting,"remove_meeting")
        meeting.allocation_revision += 1
        return ok(project_store.detail(session,project))


def item_history(request,kind,eid):
    with request.app.state.db.read() as session:
        entity = session.get(ledger.MODELS[kind],eid)
        if not entity:
            raise AppError(404,40401,"项目条目不存在")
        project_store.project_row(session,entity.project_id)
        return ok(ledger.history(session,entity.project_id,kind,eid))


@router.get("/tasks/{task_id}/history", response_model=Envelope[list[EventOut]])
def task_history(request: Request, task_id: int):
    return item_history(request,"task",task_id)


@router.get("/conclusions/{conclusion_id}/history", response_model=Envelope[list[EventOut]])
def conclusion_history(request: Request, conclusion_id: int):
    return item_history(request,"conclusion",conclusion_id)


@router.get("/projects/{project_id}/history", response_model=Envelope[list[EventOut]])
def history(request: Request, project_id: int):
    with request.app.state.db.read() as session:
        project_store.project_row(session,project_id)
        return ok(ledger.history(session,project_id))


@router.get("/meetings/{meeting_id}/project-progress", response_model=Envelope[ProjectProgress])
def progress(request: Request, meeting_id: int, project_id: int | None = None):
    with request.app.state.db.read() as session:
        return ok(meeting_progress.get(session,meeting_row(session,meeting_id),project_id))


@router.post("/meetings/{meeting_id}/allocations:suggest", response_model=Envelope[AllocationsOut | BackgroundTaskOut])
def suggest(request: Request, meeting_id: int, background: bool = False):
    """主动请求本轮建议，可与已生效目标对照。确认前只返回推荐。"""
    return ok(allocation_service.suggest(request.app.state.db, request.app.state.settings, meeting_id, request.app.state.queue if background else None))


@router.get("/meetings/{meeting_id}/allocations", response_model=Envelope[AllocationsOut])
def allocations(request: Request, meeting_id: int):
    """回显当前归属；已确认行的 suggestion 为 null，目标及字段来自用户的确认。"""
    with request.app.state.db.read() as session:
        return ok(allocation_service.output(session, meeting_row(session, meeting_id)))


@router.post("/meetings/{meeting_id}/allocations:confirm", response_model=Envelope[AllocationsOut])
def confirm(request: Request, meeting_id: int, body: AllocationConfirm):
    return ok(allocation_service.confirm(request.app.state.db, meeting_id, body))

@router.get("/background-tasks", response_model=Envelope[BackgroundTasksOut])
def background_list(request: Request, limit: Annotated[int, Query(ge=1)] = 30):
    with request.app.state.db.read() as session:
        return ok(background_tasks.task_list(session, limit))


@router.get("/background-tasks/{task_id}", response_model=Envelope[BackgroundTaskDetail])
def background_detail(request: Request, task_id: int):
    with request.app.state.db.read() as session:
        return ok(background_tasks.detail(session, task_id))


@router.post("/projects/{project_id}/stale-items:resolve", response_model=Envelope[ProjectDetail])
def resolve_stale(request: Request, project_id: int, body: StaleResolution):
    with request.app.state.db.write() as session:
        meeting = meeting_row(session, body.source_meeting_id, lock=True)
        project = project_store.project_row(session, project_id, lock=True)
        stale_items.resolve(session, project, body)
        meeting.allocation_revision += 1
        return ok(project_store.detail(session, project))
