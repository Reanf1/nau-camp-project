"""模型只能提交原话和候选句号，最终数据库坐标一律由后端计算。"""
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .api import Kind, Presence

Nonempty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Structured(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Quote(Structured):
    quote: Nonempty
    segment_index: int | None = Field(default=None, ge=0)


class Claim(Structured):
    content: Nonempty
    evidence: list[Quote]


class Candidate(Claim):
    item_type: Kind
    owner: Annotated[str, Field(max_length=255)] | None
    owner_status: Presence
    due_date_raw: str | None
    due_date_status: Presence
    low_confidence: bool = False


class Extraction(Structured):
    summary: list[Claim] = Field(min_length=1, max_length=5)
    items: list[Candidate]
