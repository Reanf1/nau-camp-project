"""项目、归属、录音及变更历史。快照使用 JSON，原文坐标始终属于具体文档版本。"""
from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Created, Timestamps
from app.models import long_text


def reference(table, **options):
    return mapped_column(ForeignKey(table + ".id", ondelete="RESTRICT"), **options)


class Project(Timestamps, Base):
    __tablename__ = "project"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    state_revision: Mapped[int] = mapped_column(default=0, server_default="0")
    deleted: Mapped[bool] = mapped_column(default=False, server_default="0")
    # 编号独立递增；迁出或撤回任务后也不能重新使用旧编号。
    task_sequence: Mapped[int] = mapped_column(default=0, server_default="0")
    fact_sequence: Mapped[int] = mapped_column(default=0, server_default="0")


class MeetingProject(Timestamps, Base):
    __tablename__ = "meeting_project"
    __table_args__ = (UniqueConstraint("meeting_id", "project_id"),
                      CheckConstraint("relation_source IN ('candidate','confirmed')"))
    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = reference("meeting")
    project_id: Mapped[int] = reference("project")
    relation_source: Mapped[str] = mapped_column(String(16))
    confirmed_at: Mapped[datetime | None]


class MeetingDraftProject(Created, Base):
    __tablename__ = "meeting_draft_project"
    __table_args__ = (UniqueConstraint("meeting_id", "draft_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = reference("meeting")
    draft_key: Mapped[str] = mapped_column(String(128))
    project_id: Mapped[int] = reference("project")


class MeetingItemAllocation(Timestamps, Base):
    __tablename__ = "meeting_item_allocation"
    __table_args__ = (CheckConstraint("status IN ('suggested','confirmed','unassigned','superseded')"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = reference("meeting")
    minutes_item_id: Mapped[int] = reference("minutes_item", unique=True)
    project_id: Mapped[int | None] = reference("project")
    draft_key: Mapped[str | None] = mapped_column(String(128))
    proposed_new_project_name: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16))
    confirmed_at: Mapped[datetime | None]
    minutes_revision: Mapped[int | None]
    suggestion: Mapped[dict | None] = mapped_column(JSON)
    target_action: Mapped[str | None] = mapped_column(String(24))
    target_task_id: Mapped[int | None] = reference("project_task")
    target_conclusion_id: Mapped[int | None] = reference("project_fact")
    proposed_payload: Mapped[dict | None] = mapped_column(JSON)


class SpeechJob(Timestamps, Base):
    __tablename__ = "speech_job"
    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int | None] = reference("decision_topic")
    purpose: Mapped[str] = mapped_column(String(24), default="meeting_audio")
    meeting_id: Mapped[int | None] = reference("meeting")
    base_document_id: Mapped[int | None] = reference("meeting_document")
    confirmed_document_id: Mapped[int | None] = reference("meeting_document")
    request_id: Mapped[str] = mapped_column(String(36), unique=True)
    original_name: Mapped[str] = mapped_column(String(255))
    audio_path: Mapped[str] = mapped_column(Text, default="")
    audio_sha256: Mapped[str] = mapped_column(String(64))
    mime_type: Mapped[str] = mapped_column(String(128))
    file_size: Mapped[int]
    status: Mapped[str] = mapped_column(String(24), default="uploaded")
    attempt_id: Mapped[str | None] = mapped_column(String(36))
    lease_expires_at: Mapped[datetime | None]
    raw_text: Mapped[str | None] = mapped_column(long_text)
    raw_segments_json: Mapped[list] = mapped_column(JSON, default=list)
    speaker_map_json: Mapped[dict] = mapped_column(JSON, default=dict)
    final_text: Mapped[str | None] = mapped_column(long_text)
    provider: Mapped[str] = mapped_column(String(64))
    error_code: Mapped[int | None]
    error_message: Mapped[str | None] = mapped_column(Text)


class ProjectEntity(Timestamps):
    deleted: Mapped[bool] = mapped_column(default=False, server_default="0")
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = reference("project")
    title: Mapped[str] = mapped_column(String(255))
    revision_no: Mapped[int] = mapped_column(default=1)
    last_source_meeting_id: Mapped[int | None] = reference("meeting")


class ProjectTask(ProjectEntity, Base):
    __tablename__ = "project_task"
    __table_args__ = (UniqueConstraint("project_id", "task_code"),
                      CheckConstraint("status IN ('todo','in_progress','done','cancelled')"))
    origin_minutes_item_id: Mapped[int | None] = reference("minutes_item", unique=True)
    task_code: Mapped[str] = mapped_column(String(32))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="todo")
    owner: Mapped[str | None] = mapped_column(String(255))
    owner_status: Mapped[str] = mapped_column(String(16), default="unmentioned")
    due_date: Mapped[date | None]
    due_date_raw: Mapped[str | None] = mapped_column(Text)
    due_date_status: Mapped[str] = mapped_column(String(16), default="unmentioned")
    due_time_display: Mapped[str | None] = mapped_column(String(128))
    progress_note: Mapped[str | None] = mapped_column(Text)


class ProjectFact(ProjectEntity, Base):
    __tablename__ = "project_fact"
    __table_args__ = (UniqueConstraint("project_id", "fact_code"), UniqueConstraint("project_id", "metric_key"),
                      CheckConstraint("status IN ('active','resolved','conflict','archived')"),
                      CheckConstraint("fact_type IN ('arrangement','metric','risk','scope')"))
    origin_minutes_item_id: Mapped[int | None] = reference("minutes_item")
    fact_code: Mapped[str] = mapped_column(String(32))
    fact_type: Mapped[str] = mapped_column(String(16))
    metric_key: Mapped[str | None] = mapped_column(String(128))
    current_value: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="active")
    conflict_notes: Mapped[str | None] = mapped_column(Text)


class ProjectReview(Timestamps, Base):
    __tablename__ = "project_review"
    __table_args__ = (UniqueConstraint("project_id", "meeting_id", "minutes_revision", "allocation_revision",
                                       "base_state_revision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = reference("project")
    meeting_id: Mapped[int] = reference("meeting")
    minutes_id: Mapped[int] = reference("minutes")
    minutes_revision: Mapped[int]
    allocation_revision: Mapped[int]
    base_state_revision: Mapped[int]
    expected_state_revision: Mapped[int]
    status: Mapped[str] = mapped_column(String(24))
    attempt_id: Mapped[str | None] = mapped_column(String(36))
    lease_expires_at: Mapped[datetime | None]


class Change(Created):
    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int | None] = reference("project_review")
    project_id: Mapped[int] = reference("project")
    source_minutes_item_id: Mapped[int | None] = reference("minutes_item")
    ordinal: Mapped[int] = mapped_column(default=1)
    change_type: Mapped[str] = mapped_column(String(32))
    candidates_json: Mapped[list] = mapped_column(JSON, default=list)
    needs_target_selection: Mapped[bool] = mapped_column(default=False)
    source_refs: Mapped[list] = mapped_column(JSON, default=list)
    proposed_payload: Mapped[dict] = mapped_column(JSON, default=dict)
    before_snapshot: Mapped[dict | None] = mapped_column(JSON)
    after_snapshot: Mapped[dict | None] = mapped_column(JSON)
    change_reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    resolve_request_id: Mapped[str | None] = mapped_column(String(36))
    resolved_at: Mapped[datetime | None]


class TaskChange(Change, Base):
    __tablename__ = "task_change"
    __table_args__ = (UniqueConstraint("review_id", "ordinal"),)
    target_task_id: Mapped[int | None] = reference("project_task")
    expected_task_revision: Mapped[int | None]


class FactChange(Change, Base):
    __tablename__ = "fact_change"
    __table_args__ = (UniqueConstraint("review_id", "ordinal"),)
    target_fact_id: Mapped[int | None] = reference("project_fact")
    expected_fact_revision: Mapped[int | None]
    proposed_metric_key: Mapped[str | None] = mapped_column(String(128))

class ProjectEvent(Created, Base):
    """一次有效贡献的补丁独立保存；历史回放无需读取项目当前字段。"""
    __tablename__ = "project_event"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = reference("project")
    action: Mapped[str] = mapped_column(String(24))
    source_kind: Mapped[str] = mapped_column(String(12))
    meeting_id: Mapped[int | None] = reference("meeting")
    source_minutes_item_id: Mapped[int | None] = reference("minutes_item")
    source_item_type: Mapped[str | None] = mapped_column(String(20))
    source_content: Mapped[str | None] = mapped_column(Text)
    task_id: Mapped[int | None] = reference("project_task")
    conclusion_id: Mapped[int | None] = reference("project_fact")
    target_code: Mapped[str | None] = mapped_column(String(32))
    target_title: Mapped[str] = mapped_column(Text)
    source_refs: Mapped[list] = mapped_column(JSON, default=list)
    sequence_no: Mapped[int | None]
    patch: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    before_snapshot: Mapped[dict | None] = mapped_column(JSON)
    after_snapshot: Mapped[dict | None] = mapped_column(JSON)
    affected_items: Mapped[list] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(default=True, server_default="1")


class BackgroundTask(Timestamps, Base):
    __tablename__ = "background_task"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_type: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(12))
    title: Mapped[str] = mapped_column(Text)
    meeting_id: Mapped[int | None] = reference("meeting")
    speech_job_id: Mapped[int | None] = reference("speech_job")
    attempt_id: Mapped[str | None] = mapped_column(String(36))
    progress_current: Mapped[int] = mapped_column(default=0)
    progress_total: Mapped[int] = mapped_column(default=0)
    progress_text: Mapped[str] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class MinutesDateWarning(Base):
    __tablename__ = "minutes_date_warning"
    item_id: Mapped[int] = reference("minutes_item", primary_key=True)
    suggested_due_display: Mapped[str] = mapped_column(String(128))


class KeptStaleContribution(Base):
    __tablename__ = "kept_stale_contribution"
    event_id: Mapped[int] = reference("project_event", primary_key=True)


class MeetingSuggestionLease(Base):
    """同步与排队的识别请求共用一个会议占位，防止较晚的结果覆盖新建议。"""
    __tablename__ = "meeting_suggestion_lease"
    meeting_id: Mapped[int] = reference("meeting", primary_key=True)
    attempt_id: Mapped[str] = mapped_column(String(36))
