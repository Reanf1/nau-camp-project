"""前后端共用的公开契约。显式维护字段，避免将生成锁或配置密钥送到前端。"""
import re
from datetime import date, datetime, timezone
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import AliasChoices, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, PlainSerializer, computed_field, field_validator, model_validator

from pydantic.json_schema import SkipJsonSchema

Kind = Literal["conclusion", "question", "action_item"]
Presence = Literal["explicit", "tbd", "unmentioned"]
Match = Literal["exact", "normalized", "fuzzy", "manual"]
Confirmation = Literal["ai_confirmed", "manual_confirmed", "unconfirmed"]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Hour = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
Names = list[Annotated[str, Field(max_length=128)]]
T = TypeVar("T")


def calendar_date(value):
    # 阻止 Pydantic 将时间戳或午夜日期时间自动转成日期。
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("会议日期须为 YYYY-MM-DD")
    return value


MeetingDate = Annotated[date, BeforeValidator(calendar_date)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Envelope(BaseModel, Generic[T]):
    code: int
    message: str
    data: T
    trace_id: str


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True, json_schema_serialization_defaults_required=True)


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
    audio_formats: list[str]
    max_audio_duration_seconds: int
    max_audio_upload_mb: int
    max_doc_upload_mb: int


class VoiceCapability(Capability):
    mode: Literal["mock", "cloud", "disabled"]
    voice: str


class Capabilities(BaseModel):
    llm: Capability
    asr: Capability
    tts: VoiceCapability
    realtime_voice: VoiceCapability
    limits: Limits


def utc_iso(value: datetime) -> str:
    # 数据库中的无时区值是 UTC，外部传入的有时区值先换算到 UTC。
    return (value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


UtcTime = Annotated[datetime, PlainSerializer(utc_iso, return_type=str), Field(json_schema_extra={"format": "date-time"})]


class CreatedOut(Out):
    created_at: UtcTime


class Timed(CreatedOut):
    updated_at: UtcTime


def split_meeting_datetime(data):
    if isinstance(data, dict) and data.get("meeting_datetime") is not None:
        value = data["meeting_datetime"]
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}", value):
            raise ValueError("会议时间须为 YYYY-MM-DDTHH:mm")
        day, hour = value.split("T")
        return {**data, "meeting_date": day, "meeting_hour": hour}
    return data


class MeetingTime(Out):
    meeting_date: date
    meeting_hour: Hour

    @computed_field
    @property
    def meeting_datetime(self) -> str:
        return f"{self.meeting_date}T{self.meeting_hour}"


SpeakerName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
SpeakerMap = dict[SpeakerName, SpeakerName]
UncertainSegments = list[Annotated[int, Field(ge=0)]]


class ProofFields(Input):
    speaker_map: SpeakerMap = Field(default_factory=dict)
    uncertain_segments: UncertainSegments = Field(default_factory=list)


class MeetingCreate(ProofFields):
    meeting_datetime: str | None = None
    _split_time = model_validator(mode="before")(split_meeting_datetime)
    speech_job_id: int | None = None
    title: Title
    meeting_date: MeetingDate
    meeting_hour: Hour
    participants: Names = Field(default_factory=list)
    raw_text: str | None = None
    input_mode: Literal["text", "audio"] = "text"
    project_id: int | None = None

    @model_validator(mode="after")
    def check_input(self):
        if self.input_mode == "text" and self.raw_text is None:
            raise ValueError("文本会议需要 raw_text")
        if self.input_mode == "audio" and self.raw_text:
            raise ValueError("录音会议请在建会后上传音频")
        if self.speech_job_id is not None and self.input_mode != "text":
            raise ValueError("绑定草稿录音时请提交校对好的原文")
        if self.speech_job_id is None and (self.speaker_map or self.uncertain_segments):
            raise ValueError("录音校对信息需要 speech_job_id")
        return self


class MeetingEdit(Input):
    meeting_datetime: str | None = None
    _split_time = model_validator(mode="before")(split_meeting_datetime)
    expected_title: str | None = None
    expected_meeting_date: date | None = None
    expected_meeting_hour: str | None = None
    expected_participants: list[str] | None = None
    title: Title | SkipJsonSchema[None] = None
    meeting_date: MeetingDate | SkipJsonSchema[None] = None
    meeting_hour: Hour | SkipJsonSchema[None] = None
    participants: Names | SkipJsonSchema[None] = None

    @field_validator("title", "meeting_date", "meeting_hour", "participants")
    @classmethod
    def provided_value(cls, value):
        if value is None:
            raise ValueError("提供的字段不能为空值")
        return value


class TranscriptInput(Input):
    raw_text: str


class ParsedDocumentOut(Out):
    raw_text: str
    char_count: int
    filename: str


class MetadataExtractOut(Out):
    title: Title | None
    meeting_date: date | None
    meeting_hour: Hour | None
    participants: Names


class DocumentCreate(TranscriptInput):
    expected_document_id: int | None = None
    expected_revision_no: int | None = None
    confirm_overwrite: bool = False
    speech_job_id: int | None = None
    speaker_map: SpeakerMap | None = None
    uncertain_segments: UncertainSegments | None = None

    @model_validator(mode="after")
    def check_proof(self):
        if self.speech_job_id is None and (self.speaker_map or self.uncertain_segments):
            raise ValueError("录音校对信息需要 speech_job_id")
        return self


class Generate(Input):
    expected_document_id: int | None = None
    expected_revision_no: int | None = None
    mode: Literal["ensure", "regenerate"] = "ensure"
    scope: Literal["all", "summary", "items"] = Field(
        default="all", validation_alias=AliasChoices("scope", "regenerate_scope"))
    confirm_overwrite: bool = False
    guidance: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def ensure_full_scope(self):
        if self.mode == "ensure" and self.scope != "all":
            raise ValueError("首次生成须选择全部内容")
        return self

    @field_validator("guidance", mode="before")
    @classmethod
    def trim_guidance(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value


class Ref(Input):
    document_id: int = Field(strict=True)
    segment_index: int = Field(strict=True)
    char_start: int = Field(strict=True)
    char_end: int = Field(strict=True)
    quote: str
    match_level: Match
    anchor_texts: list[str] | None = None

    @field_validator("anchor_texts", mode="before")
    @classmethod
    def clean_anchors(cls, values):
        # 锚点是可选的显示提示；原文坐标和引文本身仍须严格校验。
        if not isinstance(values, list):
            return None
        return list(dict.fromkeys(v.strip() for v in values if isinstance(v, str) and v.strip()))


class ItemEdit(Input):
    id: int | None = None
    item_type: Kind | SkipJsonSchema[None] = None
    content: str | SkipJsonSchema[None] = None
    owner: str | None = Field(None, max_length=255)
    owner_status: Presence | SkipJsonSchema[None] = None
    due_date: date | None = None
    due_date_raw: str | None = None
    due_date_status: Presence | SkipJsonSchema[None] = None
    due_time_display: str | None = Field(None, max_length=128)
    confirm: bool = False
    confirmation_source: Literal["manual_confirmed", "unconfirmed"] | None = None
    status: Annotated[str, Field(min_length=1, max_length=32)] | SkipJsonSchema[None] = None
    source_refs: list[Ref] | SkipJsonSchema[None] = None


class MinutesEdit(Input):
    revision_no: int = Field(ge=0)
    summary: str | SkipJsonSchema[None] = None
    summary_source_refs: list[Ref] | SkipJsonSchema[None] = None
    items: list[ItemEdit] = Field(default_factory=list)
    delete_item_ids: list[int] = Field(default_factory=list)


class ProjectRef(Ref):
    meeting_id: int | None = None


class LinkedProjectSummary(Out):
    id: int
    name: str
    relation_source: Literal["candidate", "confirmed"]


class ProjectItemSync(Out):
    project_id: int
    project_name: str
    entity_type: Literal["task", "conclusion"]
    conclusion_id: int | None = None
    conclusion_code: str | None = None
    status: str
    task_id: int | None = None
    task_code: str | None = None
    progress_note: str | None = None
    fact_id: int | None = None
    fact_code: str | None = None
    current_value: str | None = None
    conflict_notes: str | None = None


class MeetingOut(Timed, MeetingTime):
    has_minutes: bool = False
    projects: list[LinkedProjectSummary] = Field(default_factory=list)
    has_active_document: bool = False
    latest_speech_job_status: str | None = None
    id: int
    title: str
    meeting_date: date
    meeting_hour: Hour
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


class DocumentOut(CreatedOut):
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
    project_sync: ProjectItemSync | None = None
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
    due_time_display: str | None
    confidence: int = Field(ge=0, le=100)
    confirmation_source: Confirmation
    status: str
    source_refs: list[Ref]
    evidence_status: Literal["verified", "needs_review", "manual"]
    review_hint: str | None
    is_manually_edited: bool


class DateChangeWarning(Out):
    item_id: int
    content: str
    due_date_raw: str
    current_due_display: str | None
    suggested_due_display: str


class MinutesOut(Timed):
    date_change_warnings: list[DateChangeWarning]
    id: int
    meeting_id: int
    document_id: int | None
    status: Literal["pending", "generating", "saved", "failed"]
    needs_regenerate: bool
    summary_needs_regenerate: bool
    last_generation_error: str | None
    summary: str
    summary_source_refs: list[Ref]
    revision_no: int
    model_name: str | None
    prompt_version: str | None
    conclusions: list[ItemOut]
    action_items: list[ItemOut]
    pending_items: list[ItemOut]


class AuditOut(Out):
    id: int
    biz_type: str
    biz_id: int
    action: str
    before_json: dict | None
    after_json: dict | None
    trace_id: str
    created_at: UtcTime
