"""阶段一 HTTP 路由，只负责协议解析、调度服务与封装响应。"""
import json
from typing import Literal, Type
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.core.errors import AppError, ok
from app.schemas.api import (AuditOut, Capabilities, DocumentCreate, DocumentOut, Envelope, Generate, Health,
                             MeetingCreate, MeetingEdit, MeetingOut, MetadataExtractOut, MinutesEdit, MinutesOut,
                             ParsedDocumentOut, TimeInfo, TranscriptInput)
from app.schemas.projects import BackgroundTaskOut
from app.services.transcript_file import read_transcript
from app.services import export_service, llm_client, meeting_service, minutes_service, system_service

error_responses = {status: {"model": Envelope[dict | list | None]} for status in
                   (404, 409, 413, 415, 422, 429, 500, 502, 503, 504)}
router = APIRouter(prefix="/api/v1", responses=error_responses)
health_router = APIRouter(responses={503: error_responses[503]})


@health_router.get("/health", response_model=Envelope[Health])
def health(request: Request):
    return ok(system_service.health(request.app.state.db))


@router.get("/time", response_model=Envelope[TimeInfo])
def current_time():
    return ok(system_service.current_time())


@router.get("/system/capabilities", response_model=Envelope[Capabilities])
def capabilities(request: Request):
    return ok(system_service.capabilities(request.app.state.settings))


def body_spec(model):
    schema = model.model_json_schema()
    form = dict(schema["properties"])
    form.pop("raw_text")
    for field in ("speech_job_id", "speaker_map", "uncertain_segments"):
        form.pop(field, None)
    if "participants" in form:
        form["participants"] = {"type": "string", "description": "参会人 JSON 字符串数组"}
    form["file"] = {"type": "string", "format": "binary"}
    multipart = {"type": "object", "properties": form,
                 "required": ["file" if k == "raw_text" else k for k in schema["required"]]}
    if model is MeetingCreate:
        # 默认文本建会必须提供原文；只有录音壳可以省略。
        for target, field in ((schema, "raw_text"), (multipart, "file")):
            target["required"] = [k for k in target["required"] if k not in ("meeting_date", "meeting_hour")]
            target["anyOf"] = [{"required": ["meeting_datetime"]}, {"required": ["meeting_date", "meeting_hour"]}]
            target["allOf"] = [{"if": {"properties": {"input_mode": {"const": "audio"}}, "required": ["input_mode"]},
                                "then": {}, "else": {"required": [field], "properties": {field: {"type": "string"}}}}]
    return {"requestBody": {"required": True, "content": {
        "application/json": {"schema": schema}, "multipart/form-data": {"schema": multipart}}}}


async def uploaded_text(request, upload):
    if not isinstance(upload, StarletteUploadFile) or not (upload.filename or "").lower().endswith((".txt", ".docx")):
        raise AppError(415, 41500, "请选择 UTF-8 .txt 或 .docx 文件")
    limit = request.app.state.settings.max_doc_upload_mb * 1024**2
    blob = await upload.read(limit + 1)
    if len(blob) > limit:
        raise AppError(413, 41300, "文件超过上传上限", {"limit_bytes": limit})
    try:
        return await run_in_threadpool(read_transcript, upload.filename, blob, limit)
    except UnicodeDecodeError as exc:
        raise AppError(422, 42200, "请使用 UTF-8 编码的 .txt 文件") from exc


async def transcript_body(request, model: Type[MeetingCreate] | Type[TranscriptInput]):
    content_type = request.headers.get("content-type", "").split(";")[0].lower()
    try:
        if content_type == "application/json":
            return model.model_validate(await request.json())
        if content_type != "multipart/form-data":
            raise AppError(415, 41500, "请提交 JSON 或上传 .txt 或 .docx 文件")
        async with request.form() as form:
            upload = form.get("file")
            data = dict(form)
            data.pop("file", None)
            if model is DocumentCreate and "speech_job_id" in data:
                raise AppError(422, 42200, "录音校对稿请使用 JSON 提交")
            shell = model is MeetingCreate and data.get("input_mode") == "audio"
            if not (upload is None and shell):
                if shell or "raw_text" in data:
                    raise AppError(422, 42200, "请只选择一种原文输入方式")
                data["raw_text"] = await uploaded_text(request, upload)
            if "participants" in data:
                try:
                    data["participants"] = json.loads(data["participants"])
                except (ValueError, TypeError) as exc:
                    raise AppError(422, 42200, "参会人须为 JSON 字符串数组",
                                   [{"field": "body.participants", "message": "参会人须为 JSON 字符串数组"}]) from exc
            return model.model_validate(data)
    except ValidationError as exc:
        details = [{"field": ".".join(map(str, ("body", *e["loc"]))), "message": e["msg"]} for e in exc.errors()]
        raise AppError(422, 42200, "请求字段不正确", details) from exc
    except (ValueError, TypeError) as exc:
        raise AppError(422, 42200, "请求字段、JSON 或文件编码不正确") from exc


@router.post("/meetings", response_model=Envelope[MeetingOut], openapi_extra=body_spec(MeetingCreate))
async def create_meeting(request: Request):
    body = await transcript_body(request, MeetingCreate)
    return ok(await run_in_threadpool(meeting_service.create, request.app.state.db, request.app.state.settings, body))


@router.get("/meetings", response_model=Envelope[list[MeetingOut]])
def meetings(request: Request, q: str | None = None, project_id: int | None = None, include_candidates: bool | None = None):
    if include_candidates is None:
        include_candidates = project_id is None
    return ok(meeting_service.list_meetings(request.app.state.db, q, project_id, include_candidates))


@router.post("/meetings/parse-document", response_model=Envelope[ParsedDocumentOut])
async def parse_document(request: Request, file: UploadFile = File(...)):
    raw = await uploaded_text(request, file)
    if not raw.strip():
        raise AppError(422, 42210, "会议原文不能为空")
    if len(raw) > request.app.state.settings.t1_max_chars:
        raise AppError(413, 41300, "会议原文超过字数上限")
    return ok(ParsedDocumentOut(raw_text=raw, char_count=len(raw), filename=file.filename))


@router.post("/meetings/extract-metadata", response_model=Envelope[MetadataExtractOut], openapi_extra=body_spec(TranscriptInput))
async def extract_metadata(request: Request):
    body = await transcript_body(request, TranscriptInput)
    return ok(await run_in_threadpool(llm_client.extract_metadata, request.app.state.db, request.app.state.settings, body.raw_text))


@router.get("/meetings/{meeting_id}", response_model=Envelope[MeetingOut])
def meeting(request: Request, meeting_id: int):
    return ok(meeting_service.get(request.app.state.db, meeting_id))


@router.delete("/meetings/{meeting_id}", response_model=Envelope[MeetingOut])
def delete_meeting(request: Request, meeting_id: int):
    return ok(meeting_service.delete(request.app.state.db, meeting_id))


@router.patch("/meetings/{meeting_id}", response_model=Envelope[MeetingOut])
def edit_meeting(request: Request, meeting_id: int, body: MeetingEdit):
    return ok(meeting_service.edit(request.app.state.db, meeting_id, body))


@router.post("/meetings/{meeting_id}/documents", response_model=Envelope[DocumentOut], openapi_extra=body_spec(DocumentCreate))
async def replace_document(request: Request, meeting_id: int):
    body = await transcript_body(request, DocumentCreate)
    return ok(await run_in_threadpool(meeting_service.replace_document, request.app.state.db,
                                      request.app.state.settings, meeting_id, body))


@router.post("/meetings/{meeting_id}/documents/upload", response_model=Envelope[DocumentOut])
async def upload_document(request: Request, meeting_id: int, file: UploadFile = File(...),
                          confirm_overwrite: bool = Form(False), expected_document_id: int | None = Form(None),
                          expected_revision_no: int | None = Form(None)):
    body = DocumentCreate(raw_text=await uploaded_text(request, file), confirm_overwrite=confirm_overwrite,
                          expected_document_id=expected_document_id, expected_revision_no=expected_revision_no)
    return ok(await run_in_threadpool(meeting_service.replace_document, request.app.state.db,
                                      request.app.state.settings, meeting_id, body))


@router.get("/meetings/{meeting_id}/document", response_model=Envelope[DocumentOut])
def current_document(request: Request, meeting_id: int):
    return ok(meeting_service.document(request.app.state.db, meeting_id))


@router.get("/meetings/{meeting_id}/documents/{document_id}", response_model=Envelope[DocumentOut])
def historical_document(request: Request, meeting_id: int, document_id: int):
    return ok(meeting_service.document(request.app.state.db, meeting_id, document_id))


@router.get("/meetings/{meeting_id}/audit-logs", response_model=Envelope[list[AuditOut]])
def audit_logs(request: Request, meeting_id: int):
    return ok(meeting_service.history(request.app.state.db, meeting_id))


@router.post("/meetings/{meeting_id}/minutes:generate", response_model=Envelope[MinutesOut | BackgroundTaskOut])
def generate(request: Request, meeting_id: int, body: Generate = Generate(), background: bool = False):
    return ok(minutes_service.generate(request.app.state.db, request.app.state.settings, meeting_id, body, request.app.state.queue if background else None))


@router.get("/meetings/{meeting_id}/minutes", response_model=Envelope[MinutesOut])
def minutes(request: Request, meeting_id: int):
    return ok(minutes_service.get(request.app.state.db, meeting_id))


@router.patch("/minutes/{minutes_id}", response_model=Envelope[MinutesOut])
def edit(request: Request, minutes_id: int, body: MinutesEdit):
    return ok(minutes_service.edit(request.app.state.db, minutes_id, body))


@router.get("/minutes/{minutes_id}/export", response_class=Response,
            responses={200: {"content": {mime: {"schema": {"type": "string", "format": "binary"}}
                                         for mime in export_service.FORMATS.values()}}})
def export(request: Request, minutes_id: int, format: Literal["docx", "xlsx", "md"]):
    content, filename = export_service.render(request.app.state.db, minutes_id, format)
    encoded = quote(filename, safe="")
    attachment = f'attachment; filename="minutes-{minutes_id}.{format}"; ' + f"filename*=UTF-8''{encoded}"
    return Response(content, media_type=export_service.FORMATS[format], headers={"Content-Disposition": attachment})

@router.post("/meetings/{meeting_id}/minutes:dismiss-date-warnings", response_model=Envelope[MinutesOut])
def dismiss_date_warnings(request: Request, meeting_id: int):
    return ok(minutes_service.dismiss_warnings(request.app.state.db, meeting_id))
