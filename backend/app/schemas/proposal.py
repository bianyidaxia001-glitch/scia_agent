"""开题报告组装的请求/响应模型（P3，2026-12-16）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ProposalCreate(BaseModel):
    """组装一份开题报告：选题方案必选，其余可选。"""

    topic_plan_id: str = Field(min_length=1)
    idea_id: str | None = None
    review_id: str | None = None
    schedule_text: str | None = Field(default=None, max_length=4000)
    title: str | None = Field(default=None, max_length=300)


class ProposalSummary(BaseModel):
    id: str
    title: str
    topic_plan_title: str
    missing_count: int
    reference_count: int
    created_at: datetime
    updated_at: datetime


class ProposalDetail(BaseModel):
    id: str
    title: str
    topic_plan_id: str
    topic_plan_title: str
    idea_id: str | None = None
    idea_title: str | None = None
    review_id: str | None = None
    review_title: str | None = None
    schedule_text: str = ""
    sections: list[dict[str, Any]]
    references: list[dict[str, Any]]
    section_count: int
    missing_count: int
    reference_count: int
    created_at: datetime
    updated_at: datetime
