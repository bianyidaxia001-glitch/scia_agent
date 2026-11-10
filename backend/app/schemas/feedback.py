"""闭环反馈、偏好库、迭代与 A/B、人工干预的请求 / 响应模型（FR4）。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.feedback import (
    ExperimentStatus,
    FeedbackTargetType,
    FeedbackVerdict,
    IterationComponent,
)
from app.services.metadata.dedup import normalize_tags


class FeedbackSubmitRequest(BaseModel):
    """提交反馈（FR4.1 / FR4.2）。"""

    target_type: FeedbackTargetType
    target_id: uuid.UUID
    verdict: FeedbackVerdict = Field(description="有用/无用/不可行/理解错误/过时/跑题/其他")
    reason_tags: list[str] = Field(default_factory=list, max_length=10)
    comment: str | None = Field(default=None, max_length=4000)
    context: dict[str, Any] = Field(
        default_factory=dict,
        description="产出该目标时的上下文（prompt_version / model / retrieval_mode / component）",
    )

    @field_validator("reason_tags")
    @classmethod
    def _clean_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)


class FeedbackPublic(BaseModel):
    """反馈对外表示。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    user_display_name: str | None = None
    target_type: str
    target_id: uuid.UUID
    target_title: str | None
    verdict: str
    reason_tags: list[str]
    comment: str | None
    context: dict[str, Any]
    component: str
    created_at: datetime
    updated_at: datetime


class FeedbackPage(BaseModel):
    """反馈分页。"""

    total: int
    page: int
    page_size: int
    items: list[FeedbackPublic]


class FeedbackStats(BaseModel):
    """反馈统计（结构化存储率 + 有用率）。"""

    total: int
    by_verdict: dict[str, int]
    useful: int
    useful_rate: float | None
    structured: int
    structured_rate: float | None
    component: str | None
    target_type: str | None
    note: str


class CoverageResult(BaseModel):
    """反馈覆盖率（FR4.1）。"""

    target_type: str
    targets: int
    with_verdict: int
    coverage_rate: float | None
    note: str


class PreferencePublic(BaseModel):
    """偏好条目。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    dimension: str
    value: str
    weight: float
    positive_count: int
    negative_count: int
    last_reason: str | None
    updated_at: datetime


class PreferenceSummary(BaseModel):
    """偏好库概览。"""

    total: int
    by_dimension: dict[str, int]
    positive_signals: int
    negative_signals: int


class IterationCreateRequest(BaseModel):
    """记录一次迭代。"""

    component: IterationComponent
    change_summary: str = Field(min_length=2, max_length=2000)
    version_from: str | None = Field(default=None, max_length=64)
    version_to: str | None = Field(default=None, max_length=64)
    evidence: dict[str, Any] = Field(default_factory=dict)


class IterationLogPublic(BaseModel):
    """迭代日志。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    component: str
    version_from: str | None
    version_to: str | None
    change_summary: str
    evidence: dict[str, Any]
    experiment_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    created_at: datetime


class VariantSpec(BaseModel):
    """实验变体定义。"""

    name: str = Field(min_length=1, max_length=100)
    is_control: bool = False
    weight: float = Field(default=1.0, gt=0)
    config: dict[str, Any] = Field(default_factory=dict)


class ExperimentCreateRequest(BaseModel):
    """创建 A/B 实验（至少 2 个变体）。"""

    name: str = Field(min_length=2, max_length=200)
    component: IterationComponent
    variants: list[VariantSpec] = Field(min_length=2, max_length=8)
    metric: str = Field(default="useful_rate", max_length=64)
    min_improvement: float = Field(default=0.10, ge=0.0, le=1.0)
    notes: str | None = Field(default=None, max_length=4000)


class VariantPublic(BaseModel):
    """变体对外表示。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    is_control: bool
    weight: float
    config: dict[str, Any]
    metric_value: float | None
    sample_size: int


class ExperimentPublic(BaseModel):
    """实验对外表示。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    component: str
    metric: str
    min_improvement: float
    status: ExperimentStatus
    notes: str | None
    created_by: uuid.UUID | None
    adopted_variant_id: uuid.UUID | None
    started_at: datetime | None
    ended_at: datetime | None
    created_at: datetime
    updated_at: datetime
    variants: list[VariantPublic] = Field(default_factory=list)


class ExperimentPage(BaseModel):
    """实验分页 / 列表。"""

    total: int
    items: list[ExperimentPublic]


class VariantMetricPublic(BaseModel):
    """变体指标。"""

    variant_id: uuid.UUID
    name: str
    is_control: bool
    sample_size: int
    useful: int
    metric_value: float | None
    improvement: float | None
    sufficient_sample: bool


class ExperimentEvaluationPublic(BaseModel):
    """实验结论（可复算）。"""

    experiment_id: uuid.UUID
    component: str
    metric: str
    min_improvement: float
    variants: list[VariantMetricPublic]
    recommended_variant_id: uuid.UUID | None
    adopt_recommended: bool
    reason: str
    notes: list[str]


class AssignmentPublic(BaseModel):
    """当前用户在实验中的分流结果。"""

    experiment_id: uuid.UUID
    variant_id: uuid.UUID
    variant_name: str
    is_control: bool
    config: dict[str, Any]


class AdoptRequest(BaseModel):
    """采纳变体。"""

    variant_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=500)


class RollbackRequest(BaseModel):
    """回滚实验。"""

    reason: str | None = Field(default=None, max_length=500)


class InterventionPublic(BaseModel):
    """干预记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_id: uuid.UUID | None
    action: str
    target_type: str
    target_id: uuid.UUID | None
    before: dict[str, Any]
    after: dict[str, Any]
    reason: str | None
    reversible: bool
    reverted_at: datetime | None
    created_at: datetime


class TagFixRequest(BaseModel):
    """修正标签。"""

    target_type: FeedbackTargetType
    target_id: uuid.UUID
    add_tags: list[str] = Field(default_factory=list, max_length=50)
    remove_tags: list[str] = Field(default_factory=list, max_length=50)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("add_tags", "remove_tags")
    @classmethod
    def _clean_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)


class ReindexRequest(BaseModel):
    """重建索引。"""

    document_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=500)


class ReasonRequest(BaseModel):
    """仅带原因的请求（再校准 / 回滚 / 样本导出附带说明）。"""

    reason: str | None = Field(default=None, max_length=500)


class ExportSamplesRequest(BaseModel):
    """导出反馈样本。"""

    component: IterationComponent | None = None
    limit: int = Field(default=500, ge=1, le=5000)


class SampleExportResult(BaseModel):
    """样本导出结果。"""

    count: int
    intervention: InterventionPublic
    samples: list[dict[str, Any]]


class ExperimentOverview(BaseModel):
    """实验总览。"""

    total: int
    by_status: dict[str, int]
    adopted: int
    adoption_rate: float | None


__all__ = [
    "AdoptRequest",
    "AssignmentPublic",
    "CoverageResult",
    "ExperimentCreateRequest",
    "ExperimentEvaluationPublic",
    "ExperimentOverview",
    "ExperimentPage",
    "ExperimentPublic",
    "ExportSamplesRequest",
    "FeedbackPage",
    "FeedbackPublic",
    "FeedbackStats",
    "FeedbackSubmitRequest",
    "InterventionPublic",
    "IterationCreateRequest",
    "IterationLogPublic",
    "PreferencePublic",
    "PreferenceSummary",
    "ReasonRequest",
    "ReindexRequest",
    "RollbackRequest",
    "SampleExportResult",
    "TagFixRequest",
    "VariantMetricPublic",
    "VariantPublic",
    "VariantSpec",
]
