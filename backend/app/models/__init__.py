"""阶段一持久化模型。删除会议或替换条目时保留历史引用。"""
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base, Created, Timestamps, utcnow

long_text = Text().with_variant(MEDIUMTEXT(), "mysql")


class Meeting(Timestamps, Base):
    __tablename__ = "meeting"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    meeting_date: Mapped[date] = mapped_column(Date)
    meeting_hour: Mapped[str] = mapped_column(String(5))
    participants: Mapped[list] = mapped_column(JSON, default=list)
    allocation_revision: Mapped[int] = mapped_column(default=0, server_default="0")
    model_name: Mapped[str | None] = mapped_column(String(128))
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class MeetingDocument(Created, Base):
    __tablename__ = "meeting_document"
    __table_args__ = (UniqueConstraint("meeting_id", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meeting.id", ondelete="RESTRICT"))
    version: Mapped[int]
    active_meeting_id: Mapped[int | None] = mapped_column(ForeignKey("meeting.id", ondelete="RESTRICT"), unique=True)
    raw_text: Mapped[str] = mapped_column(long_text)
    normalized_text: Mapped[str] = mapped_column(long_text)
    content_hash: Mapped[str] = mapped_column(String(64))
    char_count: Mapped[int]
    estimated_tokens: Mapped[int]


class MeetingSegment(Base):
    __tablename__ = "meeting_segment"
    __table_args__ = (UniqueConstraint("document_id", "segment_index"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("meeting_document.id", ondelete="CASCADE"))
    segment_index: Mapped[int]
    speaker: Mapped[str | None] = mapped_column(String(128))
    text: Mapped[str] = mapped_column(long_text)
    char_start: Mapped[int]
    char_end: Mapped[int]
    uncertain: Mapped[bool] = mapped_column(default=False, server_default="0")


class Minutes(Timestamps, Base):
    __tablename__ = "minutes"
    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meeting.id", ondelete="RESTRICT"), unique=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("meeting_document.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    needs_regenerate: Mapped[bool] = mapped_column(default=False, server_default="0")
    summary_needs_regenerate: Mapped[bool] = mapped_column(default=False, server_default="0")
    generation_attempt_id: Mapped[str | None] = mapped_column(String(36))
    target_document_id: Mapped[int | None] = mapped_column(ForeignKey("meeting_document.id", ondelete="RESTRICT"))
    source_content_hash: Mapped[str | None] = mapped_column(String(64))
    base_revision_no: Mapped[int | None]
    lease_expires_at: Mapped[datetime | None]
    last_generation_error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(long_text, default="")
    summary_source_refs: Mapped[list] = mapped_column(JSON, default=list)
    revision_no: Mapped[int] = mapped_column(default=0, server_default="0")
    model_name: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(32))


class MinutesItem(Timestamps, Base):
    __tablename__ = "minutes_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    minutes_id: Mapped[int] = mapped_column(ForeignKey("minutes.id", ondelete="RESTRICT"))
    item_type: Mapped[str] = mapped_column(String(16))
    ordinal: Mapped[int]
    content: Mapped[str] = mapped_column(long_text)
    owner: Mapped[str | None] = mapped_column(String(255))
    owner_status: Mapped[str] = mapped_column(String(16), default="unmentioned")
    due_date: Mapped[date | None]
    due_date_raw: Mapped[str | None] = mapped_column(Text)
    due_date_status: Mapped[str] = mapped_column(String(16), default="unmentioned")
    due_time_display: Mapped[str | None] = mapped_column(String(128))
    confidence: Mapped[int] = mapped_column(default=100, server_default="100")
    confirmation_source: Mapped[str] = mapped_column(String(24), default="ai_confirmed", server_default="ai_confirmed")
    status: Mapped[str] = mapped_column(String(32), default="open")
    source_refs: Mapped[list] = mapped_column(JSON, default=list)
    evidence_status: Mapped[str] = mapped_column(String(16))
    review_hint: Mapped[str | None] = mapped_column(Text)
    is_manually_edited: Mapped[bool] = mapped_column(default=False, server_default="0")
    deleted_at: Mapped[datetime | None]


class LLMCallLog(Created, Base):
    __tablename__ = "llm_call_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(64))
    attempt_no: Mapped[int]
    biz_type: Mapped[str] = mapped_column(String(32))
    minutes_id: Mapped[int | None] = mapped_column(ForeignKey("minutes.id", ondelete="RESTRICT"))
    biz_id: Mapped[int]
    provider: Mapped[str] = mapped_column(String(64))
    model_name: Mapped[str] = mapped_column(String(128))
    prompt_version: Mapped[str] = mapped_column(String(32))
    ttft_ms: Mapped[int | None]
    latency_ms: Mapped[int]
    finish_reason: Mapped[str | None] = mapped_column(String(64))
    prompt_tokens: Mapped[int | None]
    completion_tokens: Mapped[int | None]
    cached_tokens: Mapped[int | None]
    retried: Mapped[bool]
    status: Mapped[str] = mapped_column(String(16))
    error_category: Mapped[str | None] = mapped_column(String(32))
    error_message: Mapped[str | None] = mapped_column(Text)
    response_excerpt: Mapped[str | None] = mapped_column(Text)


class AuditLog(Created, Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    biz_type: Mapped[str] = mapped_column(String(32))
    biz_id: Mapped[int]
    action: Mapped[str] = mapped_column(String(32))
    before_json: Mapped[dict | None] = mapped_column(JSON)
    after_json: Mapped[dict | None] = mapped_column(JSON)
    trace_id: Mapped[str] = mapped_column(String(64))


class IdempotencyRecord(Timestamps, Base):
    __tablename__ = "idempotency_record"
    __table_args__ = (UniqueConstraint("scope", "request_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(String(128))
    request_id: Mapped[str] = mapped_column(String(36))
    request_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    stage: Mapped[str | None] = mapped_column(String(16))
    response_status: Mapped[int | None]
    response_body_json: Mapped[dict | None] = mapped_column(JSON)
    lease_expires_at: Mapped[datetime | None]

    @validates("request_id")
    def canonical_uuid(self, _, value):
        return str(UUID(value))


class SchemaMigration(Base):
    __tablename__ = "schema_migration"
    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, server_default=func.now())
    checksum: Mapped[str] = mapped_column(String(64))


# 统一模型导入入口；阶段二复用上面定义的长文本方言类型。
from .projects import (FactChange, MeetingDraftProject, MeetingItemAllocation, MeetingProject, Project,
                       ProjectFact, ProjectReview, ProjectTask, SpeechJob, TaskChange)

from .decisions import DecisionAnswer, DecisionTopic, MaterialRevision, TopicMaterial

__all__ = [
    "Meeting", "MeetingDocument", "MeetingSegment", "Minutes", "MinutesItem", "LLMCallLog",
    "AuditLog", "IdempotencyRecord", "SchemaMigration", "FactChange", "MeetingDraftProject",
    "MeetingItemAllocation", "MeetingProject", "Project", "ProjectFact", "ProjectReview",
    "ProjectTask", "SpeechJob", "TaskChange", "DecisionAnswer", "DecisionTopic",
    "MaterialRevision", "TopicMaterial", "long_text",
]
