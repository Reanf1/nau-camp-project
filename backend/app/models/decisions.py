"""决策主题只引用材料快照。每次分析始终绑定具体的材料版本。"""

from datetime import datetime

from sqlalchemy import JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Created, Timestamps
from app.models import long_text
from app.models.projects import reference


class DecisionTopic(Timestamps, Base):
    __tablename__ = "decision_topic"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    material_set_revision: Mapped[int] = mapped_column(default=0)
    deleted: Mapped[bool] = mapped_column(default=False)


class TopicMaterial(Timestamps, Base):
    __tablename__ = "topic_material"
    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int] = reference("decision_topic")
    kind: Mapped[str] = mapped_column(String(24))
    source_minutes_id: Mapped[int | None] = reference("minutes")
    current_version: Mapped[int]
    archived_at: Mapped[datetime | None]


class MaterialRevision(Created, Base):
    __tablename__ = "material_revision"
    __table_args__ = (UniqueConstraint("material_id", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    material_id: Mapped[int] = reference("topic_material")
    version: Mapped[int]
    kind: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(255))
    source_filename: Mapped[str | None] = mapped_column(String(255))
    source_format: Mapped[str] = mapped_column(String(16))
    normalized_text: Mapped[str] = mapped_column(long_text)
    content_hash: Mapped[str] = mapped_column(String(64))
    char_count: Mapped[int]
    segments_json: Mapped[list] = mapped_column(JSON)
    source_minutes_revision: Mapped[int | None]


class DecisionAnswer(Created, Base):
    __tablename__ = "decision_answer"
    __table_args__ = (UniqueConstraint("topic_id", "request_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int] = reference("decision_topic")
    speech_job_id: Mapped[int | None] = reference("speech_job")
    request_id: Mapped[str] = mapped_column(String(36))
    question_text: Mapped[str] = mapped_column(long_text)
    material_set_revision: Mapped[int]
    material_snapshot_json: Mapped[list] = mapped_column(JSON)
    judgment_status: Mapped[str] = mapped_column(String(32))
    result_json: Mapped[dict] = mapped_column(JSON)
    model_name: Mapped[str] = mapped_column(String(128))
    prompt_version: Mapped[str] = mapped_column(String(32))
