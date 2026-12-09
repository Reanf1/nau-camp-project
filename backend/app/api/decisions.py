"""阶段三主题、材料、已发布决策及语音接口。"""

from pathlib import Path
from typing import Annotated

from app.api.routes import error_responses
from app.core.errors import AppError, ok
from app.models.decisions import DecisionAnswer, DecisionTopic
from app.schemas.api import Envelope, Title
from app.schemas.decisions import (
    AskDecision,
    DecisionAnswerOut,
    DecisionProgress,
    Kind,
    MaterialCreate,
    MaterialEdit,
    MaterialOut,
    QuestionAudioOut,
    ReadAnswer,
    RevisionOut,
    TopicCreate,
    TopicEdit,
    TopicOut,
)
from app.schemas.projects import RequestId
from app.services import (
    answer_speech,
    decisions,
    material_files,
    materials,
    speech_service,
)
from fastapi import APIRouter, File, Form, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, Response
from sqlalchemy import select

router = APIRouter(prefix="/api/v1", responses=error_responses)


@router.post("/topics", response_model=Envelope[TopicOut])
def create_topic(request: Request, body: TopicCreate):
    with request.app.state.db.write() as s:
        row = DecisionTopic(**body.model_dump())
        s.add(row)
        s.flush()
        return ok(materials.topic_view(s, row))


@router.get("/topics", response_model=Envelope[list[TopicOut]])
def topics(request: Request):
    with request.app.state.db.read() as s:
        return ok(
            [
                materials.topic_view(s, row)
                for row in s.scalars(
                    select(DecisionTopic).filter_by(deleted=False).order_by(DecisionTopic.id.desc())
                )
            ]
        )


@router.get("/topics/{topic_id}", response_model=Envelope[TopicOut])
def topic(request: Request, topic_id: int):
    with request.app.state.db.read() as s:
        return ok(materials.topic_view(s, materials.topic(s, topic_id)))


@router.patch("/topics/{topic_id}", response_model=Envelope[TopicOut])
def edit_topic(request: Request, topic_id: int, body: TopicEdit):
    with request.app.state.db.write() as s:
        row = materials.topic(s, topic_id, lock=True)
        for k, v in body.model_dump(exclude_unset=True).items():
            setattr(row, k, v)
        s.flush()
        return ok(materials.topic_view(s, row))


@router.delete("/topics/{topic_id}", response_model=Envelope[TopicOut])
def delete_topic(request: Request, topic_id: int):
    with request.app.state.db.write() as s:
        row = materials.topic(s, topic_id, lock=True)
        row.deleted = True
        s.flush()
        return ok(materials.topic_view(s, row))


@router.get("/topics/{topic_id}/materials", response_model=Envelope[list[MaterialOut]])
def list_materials(request: Request, topic_id: int):
    with request.app.state.db.read() as s:
        materials.topic(s, topic_id)
        return ok(
            [
                materials.view(s, m)
                for m in s.scalars(materials.active(topic_id).order_by(materials.TopicMaterial.id))
            ]
        )


@router.post("/topics/{topic_id}/materials", response_model=Envelope[MaterialOut])
def create_material(request: Request, topic_id: int, body: MaterialCreate):
    return ok(materials.save(request.app.state.db, tid=topic_id, body=body))


def uploaded(request, file, title, kind, **ids):
    limit = request.app.state.settings.max_doc_upload_mb * 1024**2
    name = Path((file.filename or "").replace("\\", "/")).name
    if len(name) > 255:
        raise AppError(422, 42200, "文件名过长")
    fmt, text = material_files.file_text(name, file.file.read(limit + 1), limit)
    return ok(materials.save(request.app.state.db, upload=(name, fmt, text, title, kind), **ids))


@router.post("/topics/{topic_id}/materials/upload", response_model=Envelope[MaterialOut])
def upload(
    request: Request,
    topic_id: int,
    file: Annotated[UploadFile, File()],
    title: Annotated[Title | None, Form()] = None,
    kind: Annotated[Kind, Form()] = "document",
):
    return uploaded(request, file, title, kind, tid=topic_id)


@router.post("/materials/{material_id}/upload", response_model=Envelope[MaterialOut])
def reupload(
    request: Request,
    material_id: int,
    file: Annotated[UploadFile, File()],
    title: Annotated[Title | None, Form()] = None,
    kind: Annotated[Kind | None, Form()] = None,
    expected_version: Annotated[int | None, Form()] = None,
):
    return uploaded(request, file, title, kind, mid=material_id, expected_version=expected_version)


@router.patch("/materials/{material_id}", response_model=Envelope[MaterialOut])
def edit_material(request: Request, material_id: int, body: MaterialEdit):
    return ok(materials.save(request.app.state.db, mid=material_id, body=body))


@router.delete("/materials/{material_id}", response_model=Envelope[MaterialOut])
def archive_material(request: Request, material_id: int):
    return ok(materials.save(request.app.state.db, mid=material_id, archive=True))


@router.get("/materials/{material_id}/revisions/{version}", response_model=Envelope[RevisionOut])
def revision(request: Request, material_id: int, version: int):
    with request.app.state.db.read() as s:
        return ok(materials.history(s, material_id, version))


@router.post("/topics/{topic_id}/decisions", response_model=Envelope[DecisionAnswerOut | DecisionProgress])
def analyze(request: Request, topic_id: int, body: AskDecision, background: bool = False):
    state = request.app.state
    return ok(
        decisions.submit(state.db, state.settings, topic_id, body, state.queue.pool if background else None)
    )


@router.get("/topics/{topic_id}/decisions/requests/{request_id}", response_model=Envelope[DecisionProgress])
def progress(request: Request, topic_id: int, request_id: RequestId):
    return ok(decisions.progress(request.app.state.db, topic_id, request_id))


@router.get("/topics/{topic_id}/decisions", response_model=Envelope[list[DecisionAnswerOut]])
def history(request: Request, topic_id: int):
    with request.app.state.db.read() as s:
        materials.topic(s, topic_id)
        return ok(
            [
                DecisionAnswerOut.model_validate(a)
                for a in s.scalars(
                    select(DecisionAnswer).filter_by(topic_id=topic_id).order_by(DecisionAnswer.id.desc())
                )
            ]
        )


@router.get("/decisions/{answer_id}", response_model=Envelope[DecisionAnswerOut])
def answer(request: Request, answer_id: int):
    with request.app.state.db.read() as s:
        return ok(decisions.answer(s, answer_id))


@router.post("/topics/{topic_id}/question-audio", response_model=Envelope[QuestionAudioOut])
def question_audio(
    request: Request,
    topic_id: int,
    file: Annotated[UploadFile, File()],
    request_id: Annotated[RequestId, Form()],
):
    state = request.app.state
    blob = file.file.read(state.settings.max_audio_upload_mb * 1024**2 + 1)
    job = speech_service.upload(
        state.db, state.settings, None, request_id, file.filename or "", blob, None, topic_id=topic_id
    )
    if job.status == "failed":
        code = job.error_code or 50202
        raise AppError(code // 100, code, job.error_message or "语音转写失败", {"job_id": job.id})
    if not job.raw_text:
        if job.status in ("uploaded", "transcribing"):
            raise AppError(409, 40902, "语音提问正在转写")
        raise AppError(502, 50202, "转写未识别出问题正文", {"job_id": job.id})
    return ok(QuestionAudioOut(job_id=job.id, raw_text=job.raw_text))


@router.post(
    "/speech/tts",
    response_class=Response,
    responses={
        200: {
            "content": {
                t: {"schema": {"type": "string", "format": "binary"}} for t in ("audio/wav", "audio/mpeg")
            }
        }
    },
)
def tts(request: Request, body: ReadAnswer):
    path, mime = answer_speech.cached(request.app.state.db, request.app.state.settings, body)
    return FileResponse(path, media_type=mime)


@router.websocket("/topics/{topic_id}/realtime")
async def realtime(ws: WebSocket, topic_id: int):
    from app.services.realtime import serve

    await serve(ws, topic_id)
