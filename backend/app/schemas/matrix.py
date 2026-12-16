"""文献矩阵的请求/响应模型（P1，2026-12-16）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class MatrixCreate(BaseModel):
    """新建一份矩阵：勾文献即可（标题可选，不填自动生成）。"""

    doc_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    title: str | None = Field(default=None, max_length=256)


class MatrixCellUpdate(BaseModel):
    """改一格。"""

    document_id: str
    dimension: str
    text: str = Field(default="", max_length=400)


class MatrixSummary(BaseModel):
    id: str
    title: str
    doc_count: int
    status: str
    model: str | None = None
    created_at: datetime
    updated_at: datetime


class MatrixDetail(BaseModel):
    id: str
    title: str
    doc_count: int
    dimensions: list[str]
    rows: list[dict[str, Any]]
    status: str
    error: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    created_at: datetime
    updated_at: datetime
