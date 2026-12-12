"""阶段二输入和公开输出，模型建议只允许写业务字段。"""
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, AliasChoices, ConfigDict, Field, StringConstraints, model_validator

from pydantic.json_schema import SkipJsonSchema

from .api import MinutesOut, Input, Out, Presence, ProofFields, LinkedProjectSummary, ProjectRef, Timed, Title, MeetingTime, UtcTime


def canonical_uuid(value: str):
    if str(UUID(value)) != value:
        raise ValueError("request_id 须为标准小写 UUID")
    return value


RequestId = Annotated[str, AfterValidator(canonical_uuid)]
DraftKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
TaskStatus = Literal["todo", "in_progress", "done", "cancelled"]


class ProjectCreate(Input):
    name: Title
    description: str = ""


class ProjectEdit(Input):
    name: Title | SkipJsonSchema[None] = None
    description: str | SkipJsonSchema[None] = None

    @model_validator(mode="after")
    def provided(self):
        if any(getattr(self, k) is None for k in self.model_fields_set):
            raise ValueError("项目名称及说明不能设为 null")
        return self


class ProjectOut(Timed):
    id: int
    name: str
    description: str
    state_revision: int
    deleted: bool


class ProjectMeeting(MeetingTime):
    confirmed_at: UtcTime | None = None
    id: int
    title: str
    relation_source: str
    needs_resync: bool = False


class StaleProjectItem(Out):
    id: int
    event_ids: list[int]
    project_id: int
    project_name: str
    entity_type: Literal["task", "conclusion"]
    entity_id: int
    code: str
    title: str
    source_meeting_id: int
    source_meeting_title: str
    action_kind: Literal["created", "updated"]


class StaleResolution(Input):
    expected_event_ids: list[int] = Field(default_factory=list)
    entity_type: Literal["task", "conclusion"]
    entity_id: int
    source_meeting_id: int
    decision: Literal["keep", "withdraw"]


class ProjectDetail(ProjectOut):
    stale_items: list[StaleProjectItem]
    meetings: list[ProjectMeeting]


class NewProject(ProjectCreate):
    draft_key: DraftKey


class TaskPayload(Input):
    title: Title | None = None
    description: str | None = None
    status: TaskStatus | None = None
    owner: str | None = Field(None, max_length=255)
    owner_status: Presence | None = None
    due_date: date | None = None
    due_date_raw: str | None = None
    due_date_status: Presence | None = None
    due_time_display: str | None = Field(None, max_length=128)
    progress_note: str | None = None


class ConclusionPayload(Input):
    content: Reason | None = None
    note: str | None = None


class TaskEdit(TaskPayload):
    expected_revision: int | None = None


class ConclusionEdit(ConclusionPayload):
    expected_revision: int | None = None


TargetAction = Literal["create_task", "update_task", "create_conclusion", "update_conclusion"]


class Assignment(Input):
    expected_target_revision: int | None = None
    minutes_item_id: int
    decision: Literal["assign_existing", "assign_new", "unassign"]
    project_id: int | None = None
    draft_key: DraftKey | None = None

    target_action: TargetAction | None = Field(
        default=None, validation_alias=AliasChoices("target_action", "write_mode"))
    target_task_id: int | None = None
    target_conclusion_id: int | None = None
    task_payload: TaskPayload | None = None
    conclusion_payload: ConclusionPayload | None = None

    @model_validator(mode="after")
    def destination(self):
        if (self.project_id is not None, self.draft_key is not None) != (
                self.decision == "assign_existing", self.decision == "assign_new"):
            raise ValueError("归属决定与项目编号或新建建议编号不相符")
        return self


class AllocationConfirm(Input):
    request_id: RequestId
    expected_minutes_revision: int
    expected_allocation_revision: int
    new_projects: list[NewProject] = Field(default_factory=list)
    allocations: list[Assignment] = Field(min_length=1)


class SuggestedTarget(Out):
    project_id: int | None
    proposed_new_project_name: str | None
    draft_key: str | None
    target_action: TargetAction | None
    target_task_id: int | None
    target_conclusion_id: int | None
    proposed_payload: dict


class AllocationOut(Out):
    needs_resync: bool
    confirmed_at: UtcTime | None
    suggestion: SuggestedTarget | None = Field(description="本轮主动请求或待确认的建议；读取已确认行时为 null")
    applied_project_id: int | None
    allocation_status: str
    item_status: str
    owner: str | None
    owner_status: Presence
    due_date: date | None
    due_date_raw: str | None
    due_date_status: Presence
    due_time_display: str | None
    source_refs: list[ProjectRef]
    target_action: TargetAction | None
    target_task_id: int | None
    target_conclusion_id: int | None
    proposed_payload: dict
    applied_task_id: int | None
    applied_conclusion_id: int | None
    applied_payload: dict | None
    minutes_item_id: int
    item_type: str
    content: str
    project_id: int | None
    status: str
    proposed_new_project_name: str | None
    draft_key: str | None


class AllocationsOut(Out):
    stale_items: list[StaleProjectItem] = Field(default_factory=list)
    meeting_id: int
    minutes_revision: int
    allocation_revision: int
    allocations: list[AllocationOut]


class TaskOut(Timed):
    id: int
    project_id: int
    title: str
    origin_minutes_item_id: int | None
    revision_no: int
    last_source_meeting_id: int | None
    last_source_meeting_title: str | None
    last_source_meeting_deleted: bool
    last_source_minutes_item_id: int | None = None
    last_source_refs: list[ProjectRef] = Field(default_factory=list)
    deleted: bool = False
    task_code: str
    description: str | None
    status: TaskStatus
    owner: str | None
    owner_status: Presence
    due_date: date | None
    due_date_raw: str | None
    due_date_status: Presence
    due_time_display: str | None
    progress_note: str | None


class SpeechConfirm(ProofFields):
    expected_document_id: int | None = None
    expected_revision_no: int | None = None
    final_text: str
    confirm_overwrite: bool = False


class SpeechTurn(Out):
    speaker: str | None
    start_ms: int | None
    end_ms: int | None
    text: str


class SpeechOut(Timed):
    id: int
    purpose: str
    meeting_id: int | None
    base_document_id: int | None
    confirmed_document_id: int | None
    request_id: str
    original_name: str
    mime_type: str
    file_size: int
    status: Literal["uploaded", "transcribing", "pending_review", "confirmed", "failed"]
    raw_text: str | None
    raw_segments_json: list[SpeechTurn]
    speaker_map_json: dict[str, str]
    final_text: str | None
    provider: str
    error_code: int | None
    error_message: str | None

class ConclusionOut(Timed):
    id: int
    project_id: int
    conclusion_code: str
    content: str
    note: str | None
    revision_no: int
    deleted: bool
    last_source_meeting_id: int | None
    last_source_meeting_title: str | None
    last_source_meeting_deleted: bool
    last_source_minutes_item_id: int | None = None
    last_source_refs: list[ProjectRef] = Field(default_factory=list)


class LinkMeeting(Input):
    meeting_id: int


class AffectedItem(Out):
    id: int
    entity_type: Literal["task", "conclusion"]
    code: str
    title: str
    disposition: Literal["deleted", "reverted"]
    before_snapshot: dict
    after_snapshot: dict


EventAction = Literal["create_task", "update_task", "delete_task", "create_conclusion", "update_conclusion",
                      "delete_conclusion", "add_meeting", "remove_meeting", "delete_meeting",
                      "keep_stale_item", "withdraw_stale_item"]


class EventOut(Out):
    id: int
    project_id: int
    action: EventAction
    source_kind: Literal["meeting", "manual", "system"]
    created_at: UtcTime
    target_type: Literal["task", "conclusion", "meeting"]
    target_id: int
    target_code: str | None
    target_title: str
    meeting_id: int | None
    meeting_title: str | None
    meeting_datetime: str | None
    meeting_deleted: bool
    source_minutes_item_id: int | None
    source_item_type: str | None
    source_refs: list[ProjectRef]
    before_snapshot: dict | None
    after_snapshot: dict | None
    affected_items: list[AffectedItem]
    active: bool


class TaskProgress(TaskPayload):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
    id: int
    task_code: str
    steps: list[EventOut]


class ConclusionProgress(ConclusionPayload):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
    id: int
    conclusion_code: str
    steps: list[EventOut]


class BeforeMeeting(Out):
    prior_meetings: list[ProjectMeeting]
    conclusions: list[ConclusionProgress]
    tasks: list[TaskProgress]


class MeetingChanges(Out):
    project_created_in_meeting: bool
    meeting_linked: bool
    conclusion_changes: list[EventOut]
    task_changes: list[EventOut]


class ProjectProgress(Out):
    linked_projects: list[LinkedProjectSummary]
    selected_project_id: int | None
    before_meeting: BeforeMeeting
    current_meeting_changes: MeetingChanges

class BackgroundTaskOut(Timed):
    id: int
    task_type: Literal["speech_transcribe", "minutes_generate", "allocation_suggest"]
    status: Literal["queued", "running", "succeeded", "failed"]
    title: str
    meeting_id: int | None
    speech_job_id: int | None
    progress_current: int
    progress_total: int
    progress_text: str
    error_message: str | None
    started_at: UtcTime | None
    finished_at: UtcTime | None


class BackgroundTaskDetail(BackgroundTaskOut):
    result: SpeechOut | MinutesOut | AllocationsOut | None


class BackgroundTasksOut(Out):
    active_count: int
    tasks: list[BackgroundTaskOut]
