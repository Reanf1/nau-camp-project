"""主题、版本化材料、已核对答案和发布进度的公开协议。"""

from typing import Literal

from app.schemas.api import CreatedOut, Input, Out, Timed, Title, UtcTime
from app.schemas.projects import Reason, RequestId
from pydantic import BaseModel, Field, model_validator

Kind = Literal["minutes_snapshot", "requirement", "schedule", "document", "other"]
Format = Literal["paste", "minutes", "txt", "md", "docx", "xlsx", "pdf"]
JudgmentStatus = Literal["sufficient", "insufficient_evidence"]


class TopicCreate(Input):
    title: Title
    description: str = ""


class TopicEdit(Input):
    title: Title | None = None
    description: str | None = None

    @model_validator(mode="after")
    def changed(self):
        if not self.model_fields_set or any(getattr(self, k) is None for k in self.model_fields_set):
            raise ValueError("请提交要修改的主题字段")
        return self


class TopicOut(Timed):
    id: int
    title: str
    description: str
    material_set_revision: int
    active_material_count: int
    latest_analysis_at: UtcTime | None
    deleted: bool


class MaterialCreate(Input):
    source_format: Literal["paste", "minutes"] = "paste"
    kind: Kind = "document"
    title: Title | None = None
    text: str | None = None
    source_minutes_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def source(self):
        if self.source_format == "minutes":
            if self.source_minutes_id is None or self.text is not None:
                raise ValueError("导入纪要须指定源纪要编号")
        elif self.title is None or self.source_minutes_id is not None or self.kind == "minutes_snapshot":
            raise ValueError("粘贴材料须提供标题并选择普通材料类型")
        return self


class MaterialEdit(Input):
    expected_version: int | None = None
    title: Title | None = None
    kind: Kind | None = None
    text: str | None = None
    sync_from_minutes: bool = False

    @model_validator(mode="after")
    def changed(self):
        if self.sync_from_minutes and self.text is not None:
            raise ValueError("同步纪要与编辑正文请选择一种")
        if not self.sync_from_minutes and self.title is self.text is self.kind is None:
            raise ValueError("请提交需要修改的材料字段")
        return self


class MaterialOut(Timed):
    id: int
    topic_id: int
    title: str
    kind: Kind
    current_version: int
    material_revision_id: int
    source_filename: str | None
    source_format: Format
    char_count: int
    source_minutes_id: int | None
    source_minutes_revision: int | None
    source_minutes_outdated: bool
    archived_at: UtcTime | None


class MaterialSegment(Out):
    segment_index: int
    char_start: int
    char_end: int
    text: str
    location: str


class RevisionOut(CreatedOut):
    id: int
    material_id: int
    version: int
    kind: Kind
    title: str
    source_filename: str | None
    source_format: Format
    normalized_text: str
    content_hash: str
    char_count: int
    segments_json: list[MaterialSegment]
    source_minutes_revision: int | None
    is_archived: bool


class Snapshot(Out):
    material_id: int
    material_revision_id: int
    version: int
    title: str
    kind: Kind


# 模型答复只读取声明的字段。BaseModel 默认忽略扩展键，HTTP 入参另由 Input 严格校验。
class DecisionRef(BaseModel):
    material_id: int
    material_revision_id: int
    char_start: int
    char_end: int
    quote: str
    location: str = ""


class Evidence(BaseModel):
    text: Reason
    source_refs: list[DecisionRef]


class Fact(Evidence):
    label: Literal["fact"]


class Conflict(BaseModel):
    topic: Reason
    summary: Reason
    side_a: Reason
    side_a_refs: list[DecisionRef]
    side_b: Reason
    side_b_refs: list[DecisionRef]


class Judgment(BaseModel):
    summary: Reason
    stance: Reason
    label: Literal["inference"]


class NextAction(BaseModel):
    text: Reason
    label: Literal["recommendation"]


class DecisionResult(BaseModel):
    core_facts: list[Fact]
    supporting_evidence: list[Evidence]
    conflicts: list[Conflict]
    missing_info_gaps: list[Reason]
    judgment: Judgment
    next_actions: list[NextAction]
    unverified_warnings: list[str]
    speech_script: str


class AskDecision(Input):
    request_id: RequestId
    question_text: Reason
    speech_job_id: int | None = None


class DecisionAnswerOut(CreatedOut):
    id: int
    topic_id: int
    speech_job_id: int | None
    request_id: str
    question_text: str
    material_set_revision: int
    material_snapshot_json: list[Snapshot]
    judgment_status: JudgmentStatus
    result_json: DecisionResult
    model_name: str
    prompt_version: str


class DecisionProgress(Out):
    request_id: str
    status: Literal["processing", "succeeded", "failed"]
    stage: Literal["preparing", "calling_llm", "verifying", "succeeded", "failed"]
    answer_id: int | None
    error_code: int | None
    error_message: str | None


class QuestionAudioOut(Out):
    job_id: int
    raw_text: str


class ReadAnswer(Input):
    decision_answer_id: int
    voice: Title | None = None
    format: Literal["wav", "mp3"] | None = None


class TurnConfig(Input):
    mode: Literal["server_vad", "smart_turn", "manual"] = "server_vad"
    threshold: float = Field(0.5, ge=0, le=1)
    silence_duration_ms: int = Field(800, ge=100, le=10000)
