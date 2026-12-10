"""模型只能提交原话和候选句号，最终数据库坐标一律由后端计算。"""
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, StringConstraints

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
    due_date_raw: Annotated[str, Field(max_length=128)] | None
    due_date_status: Presence
    low_confidence: bool = False
    confidence: int = Field(default=90, ge=0, le=100)


class SummarySections(Structured):
    """模型逐栏给出自然语言和逐字依据，程序负责定位与渲染。"""
    # 服务端记录归并已生效，概述兜底只能使用保留的事项。此标记不属于模型协议。
    _reconciled: bool = PrivateAttr(default=False)
    discussion: list[Claim] = Field(default_factory=list)
    conclusions: list[Claim] = Field(default_factory=list)
    actions: list[Claim] = Field(default_factory=list)
    other: list[Claim] = Field(default_factory=list)


class Extraction(Structured):
    participants: list[Annotated[str, Field(max_length=128)]] = Field(default_factory=list)
    summary: SummarySections | list[Claim]
    items: list[Candidate]
