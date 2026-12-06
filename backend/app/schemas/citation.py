"""引文滚雪球的请求 / 响应模型（A-2）。"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

from app.models.document import DocumentVisibility
from app.schemas.document import DocumentPublic, DuplicateInfo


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
    #: 导入时要回传的**指针**（B3-12）。`None` 表示这条无法重新取元数据
    #: （Crossref 的 reference 里有些条目只有一句话标题、没有 DOI）——
    #: 前端据此禁用勾选，而不是让用户点了之后收到一条失败。
    source: str | None = Field(default=None, description="重取元数据要用的源")
    external_id: str | None = Field(default=None, description="该源内的条目 id")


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


class CitationImportCandidate(BaseModel):
    """要导入的一条候选：**只有指针，没有元数据**。

    故意不接收 `title` / `doi` / `year` —— 见 `services/sources/refetch.py`
    的模块注释：一旦接收，浏览器里改一个 DOI 就能把 A 写成 B，
    而且 `dedup_key` 会按它去重，之后真导入 B 时被判成重复、静默跳过。
    """

    source: str = Field(min_length=1, max_length=32, description="crossref / semantic_scholar")
    external_id: str = Field(min_length=1, max_length=512)


class CitationImportRequest(BaseModel):
    """引文候选入库请求（B3-12）。"""

    candidates: list[CitationImportCandidate] = Field(min_length=1, max_length=50)
    visibility: DocumentVisibility = Field(
        default=DocumentVisibility.private, description="新入库文献的可见范围"
    )


class CitationImportFailure(BaseModel):
    """某一条候选没能导入（不静默跳过：用户点了 5 条只进 3 条时会以为是自己点漏）。"""

    source: str
    external_id: str
    reason: str
    kind: str


class CitationImportResult(BaseModel):
    """引文候选入库结果。"""

    created: list[DocumentPublic]
    duplicates: list[DuplicateInfo]
    possible_duplicates: list[DuplicateInfo]
    failed: list[CitationImportFailure]
    message: str


class CitationExportRequest(BaseModel):
    """导出参考文献的请求（C-1）。"""

    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    style: Literal["gbt7714", "apa", "ieee", "bibtex"] = Field(
        default="gbt7714", description="引用格式"
    )
