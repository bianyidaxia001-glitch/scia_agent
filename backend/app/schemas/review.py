"""文献综述的请求 / 响应模型（FR2.5）。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.review import ReviewStatus

MIN_YEAR = 1800
MAX_YEAR = 2100


class GenerateReviewRequest(BaseModel):
    """生成综述请求。"""

    topic: str = Field(min_length=2, max_length=512, description="综述主题")
    doc_ids: list[uuid.UUID] = Field(
        default_factory=list, max_length=100, description="指定文献集；留空则按标签/年份筛选"
    )
    tag: str | None = Field(default=None, max_length=64)
    year: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    max_documents: int | None = Field(default=None, ge=1, le=100)
    max_chunks: int | None = Field(default=None, ge=1, le=100)


class ReviewSection(BaseModel):
    """综述章节。"""

    heading: str
    content: str
    citations: list[str] = Field(default_factory=list)


class ReviewCitation(BaseModel):
    """引用条目（可定位回原文片段）。"""

    key: str
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    chunk_index: int
    char_start: int
    char_end: int
    snippet: str


class SectionCheckPublic(BaseModel):
    """章节引用支撑度检查。"""

    heading: str
    citation_keys: list[str]
    valid_keys: list[str]
    support_ratio: float
    traceable: bool
    unsupported_terms: list[str] = Field(default_factory=list)


class CitationCheckPublic(BaseModel):
    """整体引用校验结果（可溯源率）。"""

    total_citations: int
    traceable_citations: int
    traceable_rate: float | None
    untraceable_sections: int
    sections: list[SectionCheckPublic] = Field(default_factory=list)


class ReviewPublic(BaseModel):
    """综述概要。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    topic: str
    status: ReviewStatus
    owner_id: uuid.UUID
    owner_display_name: str | None = None
    document_count: int
    chunk_count: int
    model: str | None
    prompt_version: str | None
    citation_total: int
    citation_traceable: int
    traceable_rate: float | None
    generation_ms: int | None
    error: str | None
    created_at: datetime
    updated_at: datetime


class ReviewDetail(ReviewPublic):
    """综述详情（结构化内容 + 引用列表 + 校验结果）。"""

    sections: list[ReviewSection] = Field(default_factory=list)
    comparison_table: dict[str, Any] | None = None
    timeline: list[dict[str, Any]] = Field(default_factory=list)
    research_gaps: list[str] = Field(default_factory=list)
    citations: list[ReviewCitation] = Field(default_factory=list)
    citation_check: CitationCheckPublic | None = None
    # 论断级审计（R9，2026-12-03）。
    # 与 citation_check 的分工：那个是章节级汇总（可溯源率），
    # 这个是逐句问题清单（哪一句没引用、哪一句引错了）。
    # 用 `dict` 而不是定义一整套嵌套模型：结构简单（见
    # services/citation_audit.py: AnswerAudit.as_dict），
    # 且这是给前端做标注用的内部结构，不需要在 OpenAPI 里展开五个子模型。
    claim_audit: dict[str, Any] | None = Field(
        default=None,
        description="逐句论断审计：orphan_sentences（无引用）/ unsupported_sentences（引用未支撑）/ problems（有问题的句子）",
    )
    retrieval_mode: str | None = Field(
        default=None, description="relevance（按主题检索命中）或 fallback_first_chunks（检索无命中时按序取块）"
    )


class ReviewPage(BaseModel):
    """综述分页结果。"""

    total: int
    page: int
    page_size: int
    items: list[ReviewPublic]
