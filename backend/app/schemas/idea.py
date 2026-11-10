"""科研 Idea 的请求 / 响应模型（FR3）。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.idea import IdeaStatus
from app.services.metadata.dedup import normalize_tags

MIN_YEAR = 1800
MAX_YEAR = 2100


class GenerateIdeaRequest(BaseModel):
    """生成 Idea 请求。"""

    topic: str = Field(min_length=2, max_length=512, description="研究方向/主题")
    doc_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    tag: str | None = Field(default=None, max_length=64)
    year: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    category: str | None = Field(default=None, max_length=64, description="可指定分类")
    max_documents: int | None = Field(default=None, ge=1, le=100)
    max_chunks: int | None = Field(default=None, ge=1, le=100)


class IdeaUpdateRequest(BaseModel):
    """人工修订 Idea。"""

    title: str | None = Field(default=None, min_length=1, max_length=256)
    summary: str | None = None
    problem: str | None = None
    method: str | None = None
    innovation: str | None = None
    feasibility: str | None = None
    resources: str | None = None
    risks: str | None = None
    category: str | None = Field(default=None, max_length=64)
    tags: list[str] | None = None

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else normalize_tags(value)


class IdeaFeedbackRequest(BaseModel):
    """收藏 / 评分 / 评论（可只提交其一）。"""

    is_favorite: bool | None = None
    rating: int | None = Field(default=None, ge=1, le=5)
    comment: str | None = Field(default=None, max_length=4000)


class IdeaSubscriptionUpdateRequest(BaseModel):
    """更新订阅偏好。"""

    tags: list[str] | None = None
    categories: list[str] | None = None
    enabled: bool | None = None

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else normalize_tags(value)


class IdeaPublic(BaseModel):
    """Idea 对外表示。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    owner_display_name: str | None = None

    title: str
    summary: str | None
    problem: str | None
    method: str | None
    innovation: str | None
    feasibility: str | None
    resources: str | None
    risks: str | None

    category: str | None
    tags: list[str]
    related_docs: list[dict[str, Any]]

    score_novelty: float
    score_feasibility: float
    score_impact: float
    score_compliance: float
    score_total: float
    score_reason: dict[str, Any] | None

    status: IdeaStatus
    published_at: datetime | None
    model: str | None
    prompt_version: str | None
    generation_ms: int | None
    error: str | None

    favorites_count: int
    comments_count: int
    rating_count: int
    rating_avg: float | None

    created_at: datetime
    updated_at: datetime


class IdeaPage(BaseModel):
    """Idea 分页结果。"""

    total: int
    page: int
    page_size: int
    items: list[IdeaPublic]


class IdeaFeedbackPublic(BaseModel):
    """反馈条目。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    idea_id: uuid.UUID
    user_id: uuid.UUID
    user_display_name: str | None = None
    is_favorite: bool
    rating: int | None
    comment: str | None
    created_at: datetime
    updated_at: datetime


class IdeaPushPublic(BaseModel):
    """推送记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    idea_id: uuid.UUID
    user_id: uuid.UUID
    channel: str
    status: str
    matched_tags: list[str]
    reason: str | None
    created_at: datetime


class IdeaPublishResult(BaseModel):
    """发布与推送结果。"""

    idea: IdeaPublic
    pushes: list[IdeaPushPublic]
    message: str


class IdeaSubscriptionPublic(BaseModel):
    """订阅偏好。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    tags: list[str]
    categories: list[str]
    enabled: bool
    updated_at: datetime


class IdeaStats(BaseModel):
    """Idea 与反馈统计（FR3 / FR4 的量化输入）。"""

    total: int
    published: int
    useful: int
    useful_rate: float | None
    rated_ideas: int
    rating_avg: float | None
    note: str


class IdeaToPlanRequest(BaseModel):
    """由 Idea 生成实验方案草稿（C-3）。"""

    target_property: str = Field(min_length=1, max_length=64, description="要优化的目标性能")
    material: str | None = Field(default=None, max_length=128)
    target_value: float | None = None
    target_direction: str = Field(default="higher_better", max_length=24)


class IdeaToPlanResult(BaseModel):
    """返回新建方案 id 与仍需补全的项。"""

    plan_id: uuid.UUID
    missing: list[str] = Field(default_factory=list)
    evidence_count: int = 0
    message: str
