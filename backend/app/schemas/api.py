"""前后端共用的公开契约。显式维护字段，避免将生成锁或配置密钥送到前端。"""
from datetime import date, datetime, timezone
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_serializer

Kind = Literal["conclusion", "question", "action_item"]
Presence = Literal["explicit", "tbd", "unmentioned"]
Match = Literal["exact", "normalized", "fuzzy", "manual"]
T = TypeVar("T")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Envelope(BaseModel, Generic[T]):
    code: int
    message: str
    data: T
    trace_id: str


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Health(BaseModel):
    status: Literal["ok"]
    database: Literal["ok"]


class TimeInfo(BaseModel):
    iso: str
    date: str
    time: str
    timestamp: int
    timezone: str


class Capability(BaseModel):
    mode: Literal["mock", "openai", "cloud"]
    provider: str
    model: str
    available: bool
    streaming: bool


class Limits(BaseModel):
    t1_max_chars: int
    t3_max_context_chars: int
    max_audio_upload_mb: int
    max_doc_upload_mb: int


class Capabilities(BaseModel):
    llm: Capability
    asr: Capability
    tts: Capability
    limits: Limits


class Timed(Out):
    created_at: datetime
    updated_at: datetime

    @field_serializer("created_at", "updated_at")
    def serialize_utc(self, value: datetime):
        return value.replace(tzinfo=timezone.utc).isoformat()


class MeetingCreate(Input):
    title: str | None = Field(None, max_length=255)
    meeting_date: date | None = None
    participants: list[Annotated[str, Field(max_length=128)]] | None = None
    raw_text: str


class DocumentCreate(Input):
    raw_text: str
    confirm_overwrite: bool = False


class Generate(Input):
    mode: Literal["ensure", "regenerate"] = "ensure"
    confirm_overwrite: bool = False


class Ref(Input):
    document_id: int = Field(strict=True)
    segment_index: int = Field(strict=True)
    char_start: int = Field(strict=True)
    char_end: int = Field(strict=True)
    quote: str
    match_level: Match


class ItemEdit(Input):
    id: int | None = None
    item_type: Kind | None = None
    content: str | None = None
    owner: str | None = Field(None, max_length=255)
    owner_status: Presence | None = None
    due_date: date | None = None
    due_date_raw: str | None = None
    due_date_status: Presence | None = None
    status: str | None = Field(None, min_length=1, max_length=32)
    source_refs: list[Ref] | None = None


class MinutesEdit(Input):
    revision_no: int = Field(ge=0)
    summary: str | None = None
    summary_source_refs: list[Ref] | None = None
    items: list[ItemEdit] = Field(default_factory=list)
    delete_item_ids: list[int] = Field(default_factory=list)


class MeetingOut(Timed):
    id: int
    title: str
    meeting_date: date | None
    participants: list[str]
    model_name: str | None
    allocation_revision: int
    deleted: bool


class Segment(Out):
    id: int
    segment_index: int
    char_start: int
    char_end: int
    speaker: str | None
    text: str
    uncertain: bool


class DocumentOut(Out):
    id: int
    meeting_id: int
    version: int
    is_active: bool
    is_deleted: bool
    raw_text: str
    normalized_text: str
    content_hash: str
    char_count: int
    estimated_tokens: int
    segments: list[Segment]


class ItemOut(Timed):
    id: int
    minutes_id: int
    item_type: Kind
    ordinal: int
    content: str
    owner: str | None
    owner_status: Presence
    due_date: date | None
    due_date_raw: str | None
    due_date_status: Presence
    status: str
    source_refs: list[Ref]
    evidence_status: Literal["verified", "needs_review", "manual"]
    review_hint: str | None
    is_manually_edited: bool


class MinutesOut(Timed):
    id: int
    meeting_id: int
    document_id: int | None
    status: Literal["pending", "generating", "saved", "failed"]
    needs_regenerate: bool
    last_generation_error: str | None
    summary: str
    summary_source_refs: list[Ref]
    revision_no: int
    model_name: str | None
    prompt_version: str | None
    conclusions: list[ItemOut]
    questions: list[ItemOut]
    action_items: list[ItemOut]
    review_items: list[ItemOut]


class AuditOut(Out):
    id: int
    biz_type: str
    biz_id: int
    action: str
    before_json: dict | None
    after_json: dict | None
    trace_id: str
    created_at: datetime

    @field_serializer("created_at")
    def serialize_utc(self, value):
        return value.replace(tzinfo=timezone.utc).isoformat()
