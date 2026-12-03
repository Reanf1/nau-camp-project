"""阶段二接口，只暴露前端所需的可编辑字段和历史快照。"""
from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from app.api.routes import error_responses
from app.core.errors import AppError, ok
from app.models.projects import Project, ProjectReview, ProjectTask, SpeechJob
from app.schemas.api import DocumentOut, Envelope
from app.schemas.projects import (AllocationConfirm, AllocationsOut, ChangeOut, FactOut, Manual, Migrate, ProjectCreate,
    ProjectDetail, ProjectEdit, ProjectOut, RequestId, Resolve, ReviewOut, SpeechConfirm, SpeechOut, TaskOut)
from app.services import allocation_service, project_changes, project_store, review_service, speech_service
from app.services.meeting_service import meeting_row

router = APIRouter(prefix="/api/v1", responses=error_responses)


@router.post("/meetings/{meeting_id}/audio", response_model=Envelope[SpeechOut])
async def upload(request: Request, meeting_id: int, file: Annotated[UploadFile, File()], request_id: Annotated[RequestId, Form()],
                 duration_seconds: Annotated[float | None, Form(ge=0, allow_inf_nan=False)] = None):
    return await upload_recording(request, meeting_id, file, request_id, duration_seconds)


@router.post("/speech/transcribe", response_model=Envelope[SpeechOut])
async def draft_audio(request: Request, file: Annotated[UploadFile, File()], request_id: Annotated[RequestId, Form()],
                      duration_seconds: Annotated[float | None, Form(ge=0, allow_inf_nan=False)] = None):
    return await upload_recording(request, None, file, request_id, duration_seconds)


async def upload_recording(request, meeting_id, file, request_id, duration_seconds):
    config = request.app.state.settings
    blob = await file.read(config.max_audio_upload_mb * 1024**2 + 1)
    return ok(await run_in_threadpool(speech_service.upload, request.app.state.db, config, meeting_id, request_id,
                                      file.filename or "", blob, duration_seconds))


@router.get("/meetings/{meeting_id}/audio/jobs", response_model=Envelope[list[SpeechOut]])
def jobs(request: Request, meeting_id: int):
    with request.app.state.db.read() as session:
        meeting_row(session, meeting_id)
        rows = session.scalars(select(SpeechJob).filter_by(meeting_id=meeting_id).order_by(SpeechJob.id.desc()))
        return ok([speech_service.view(job) for job in rows])


@router.get("/speech/jobs/{job_id}", response_model=Envelope[SpeechOut])
def job(request: Request, job_id: int):
    with request.app.state.db.read() as session:
        return ok(speech_service.view(speech_service.row(session, job_id)))


@router.get("/speech/jobs/{job_id}/audio", response_class=FileResponse, responses={206: {"description": "音频字节范围"}})
def playback(request: Request, job_id: int):
    with request.app.state.db.read() as session:
        job = speech_service.row(session, job_id)
        path = speech_service.audio_path(request.app.state.settings, job)
        if not path.is_file():
            raise AppError(404, 40401, "录音文件不存在")
        return FileResponse(path, media_type=job.mime_type)


@router.post("/speech/jobs/{job_id}:transcribe", response_model=Envelope[SpeechOut])
def transcribe(request: Request, job_id: int):
    return ok(speech_service.transcribe(request.app.state.db, request.app.state.settings, job_id))


@router.post("/meetings/{meeting_id}/audio/{job_id}:confirm", response_model=Envelope[DocumentOut])
def confirm_audio(request: Request, meeting_id: int, job_id: int, body: SpeechConfirm):
    return ok(speech_service.confirm(request.app.state.db, request.app.state.settings, meeting_id, job_id, body))


@router.post("/projects", response_model=Envelope[ProjectOut])
def create_project(request: Request, body: ProjectCreate):
    with request.app.state.db.write() as session:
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
        project = project_store.project_row(session, project_id, lock=True)
        for k, v in body.model_dump(exclude_unset=True).items():
            setattr(project, k, v)
        session.flush()
        return ok(ProjectOut.model_validate(project))


@router.delete("/projects/{project_id}", response_model=Envelope[ProjectOut])
def delete_project(request: Request, project_id: int):
    with request.app.state.db.write() as session:
        project = project_store.project_row(session, project_id, lock=True)
        project_store.soft_delete(session, project)
        session.flush()
        return ok(ProjectOut.model_validate(project))


def entities(request, pid, kind):
    with request.app.state.db.read() as session:
        project_store.project_row(session, pid)
        model = project_store.ENTITY[kind][0]
        rows = session.scalars(select(model).filter_by(project_id=pid).order_by(model.id))
        return ok([project_store.entity_out(session, kind, e) for e in rows])


@router.get("/projects/{project_id}/tasks", response_model=Envelope[list[TaskOut]])
def tasks(request: Request, project_id: int):
    return entities(request, project_id, "task")


@router.get("/projects/{project_id}/facts", response_model=Envelope[list[FactOut]])
def facts(request: Request, project_id: int):
    return entities(request, project_id, "fact")


@router.get("/tasks/{task_id}/history", response_model=Envelope[list[ChangeOut]])
def task_history(request: Request, task_id: int):
    with request.app.state.db.read() as session:
        task = session.get(ProjectTask, task_id)
        if not task:
            raise AppError(404, 40401, "任务不存在")
        project_store.project_row(session, task.project_id)
        return ok(project_store.history(session, tid=task_id))


@router.get("/projects/{project_id}/history", response_model=Envelope[list[ChangeOut]])
def history(request: Request, project_id: int):
    with request.app.state.db.read() as session:
        project_store.project_row(session, project_id)
        return ok(project_store.history(session, pid=project_id))


@router.post("/meetings/{meeting_id}/allocations:suggest", response_model=Envelope[AllocationsOut])
def suggest(request: Request, meeting_id: int):
    return ok(allocation_service.suggest(request.app.state.db, request.app.state.settings, meeting_id))


@router.get("/meetings/{meeting_id}/allocations", response_model=Envelope[AllocationsOut])
def allocations(request: Request, meeting_id: int):
    with request.app.state.db.read() as session:
        return ok(allocation_service.output(session, meeting_row(session, meeting_id)))


@router.post("/meetings/{meeting_id}/allocations:confirm", response_model=Envelope[AllocationsOut])
def confirm(request: Request, meeting_id: int, body: AllocationConfirm):
    return ok(allocation_service.confirm(request.app.state.db, meeting_id, body))


@router.post("/projects/{project_id}/meetings/{meeting_id}/reviews:generate", response_model=Envelope[ReviewOut])
def review(request: Request, project_id: int, meeting_id: int):
    return ok(review_service.generate(request.app.state.db, request.app.state.settings, project_id, meeting_id))


@router.get("/projects/{project_id}/meetings/{meeting_id}/reviews/latest", response_model=Envelope[ReviewOut | None])
def latest(request: Request, project_id: int, meeting_id: int):
    with request.app.state.db.read() as session:
        meeting_row(session, meeting_id)
        project_store.project_row(session, project_id)
        entry = session.scalar(select(ProjectReview).filter_by(project_id=project_id, meeting_id=meeting_id)
                               .order_by(ProjectReview.id.desc()).limit(1))
        return ok(project_store.review_out(session, entry) if entry else None)


@router.post("/project-reviews/{review_id}:resolve", response_model=Envelope[ReviewOut])
def resolve(request: Request, review_id: int, body: Resolve):
    return ok(review_service.resolve(request.app.state.db, review_id, body))


@router.post("/projects/{project_id}/manual-changes", response_model=Envelope[TaskOut | FactOut])
def manual(request: Request, project_id: int, body: Manual):
    return ok(project_changes.manual(request.app.state.db, project_id, body))


@router.post("/tasks/{task_id}:migrate", response_model=Envelope[TaskOut])
def migrate(request: Request, task_id: int, body: Migrate):
    return ok(project_changes.migrate(request.app.state.db, task_id, body))
