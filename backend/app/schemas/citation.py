"""引文滚雪球的请求 / 响应模型（A-2）。"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field


class CitationExpandRequest(BaseModel):
    """从选中文献出发扩展引文网络。"""

    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    direction: Literal["references", "citations"] = Field(
        default="references",
        description="references=看它们引用了谁；citations=看谁引用了它们",
    )
    depth: int = Field(default=1, ge=1, le=2, description="扩展层数，上限 2")
    per_seed: int = Field(default=20, ge=1, le=100, description="每篇种子每源最多取多少条")


class CitationCandidate(BaseModel):
    """一条候选文献（尚未入库）。"""

    key: str = Field(description="去重键，回传时用于标识勾选项")
    title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    url: str | None = None
    abstract: str | None = None
    sources: list[str] = Field(default_factory=list, description="哪些源提供了它")
    seed_titles: list[str] = Field(default_factory=list, description="由哪些种子文献扩展而来")
    in_library: bool = Field(default=False, description="文献库中是否已存在")


class CitationFailure(BaseModel):
    """一次失败（不静默跳过，让用户知道为什么少了结果）。"""

    seed_title: str
    source: str
    reason: str
    kind: str


class CitationExpandResult(BaseModel):
    candidates: list[CitationCandidate]
    seeds: int
    queries: int
    failed: list[CitationFailure] = Field(default_factory=list)
    truncated: bool = False
    direction: str
    depth: int


class CitationExportRequest(BaseModel):
    """导出参考文献的请求（C-1）。"""

    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    style: Literal["gbt7714", "apa", "ieee", "bibtex"] = Field(
        default="gbt7714", description="引用格式"
    )
