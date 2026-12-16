"""答辩模拟的请求/响应模型（P2，2026-12-16）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class DefenseCreate(BaseModel):
    """新建一份答辩模拟：选一篇论文草稿或一份综述，可附 0–5 个关键概念。"""

    source_type: Literal["paper", "review"]
    source_id: str = Field(min_length=1)
    concepts: list[str] = Field(default_factory=list, max_length=12)


class DefenseQuestionUpdate(BaseModel):
    """改一条问题（目前只有「加入待办」）。"""

    todo: bool


class DefenseSummary(BaseModel):
    id: str
    title: str
    source_type: str
    source_title: str
    question_count: int
    todo_count: int
    status: str
    created_at: datetime
    updated_at: datetime


class DefenseDetail(BaseModel):
    id: str
    source_type: str
    source_id: str
    source_title: str
    title: str
    concepts: list[str]
    questions: list[dict[str, Any]]
    question_count: int
    todo_count: int
    status: str
    error: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    created_at: datetime
    updated_at: datetime


class DefenseSourceOption(BaseModel):
    """可选来源（前端下拉）。"""

    id: str
    title: str
    kind: str
    detail: str = ""
