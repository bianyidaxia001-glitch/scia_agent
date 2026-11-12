"""实验记录相关的 Pydantic 模型（菜单 #6 左栏）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

STATUS_VALUES = ("planning", "running", "finished", "failed")


class MetricItem(BaseModel):
    """单条指标：名称、数值、单位。"""

    name: str = Field(..., min_length=1, description="指标名，如「抗拉强度」")
    value: float | str = Field(..., description="数值或文本值")
    unit: str | None = Field(default=None, description="单位，如 MPa")


class ExperimentCreate(BaseModel):
    """新增一条实验记录。"""

    title: str = Field(..., min_length=1, max_length=300, description="实验标题")
    topic_plan_id: UUID | None = Field(default=None, description="关联的选题方案，可空")
    status: str = Field(default="planning", description="planning/running/finished/failed")
    conditions: dict[str, Any] = Field(default_factory=dict, description="材料/设备/工艺参数")
    metrics: list[MetricItem] = Field(default_factory=list, description="指标列表")
    metrics_key: dict[str, Any] = Field(
        default_factory=dict,
        description="归一化检索键，用于对比页等值匹配；不传则由后端从 metrics 生成",
    )
    figure_refs: list[dict[str, Any]] = Field(default_factory=list, description="图表引用")
    notes: str | None = Field(default=None, description="备注")


class ExperimentUpdate(BaseModel):
    """编辑实验记录，所有字段可选，只改传上来的那些。"""

    title: str | None = Field(default=None, min_length=1, max_length=300)
    topic_plan_id: UUID | None = None
    status: str | None = None
    conditions: dict[str, Any] | None = None
    metrics: list[MetricItem] | None = None
    metrics_key: dict[str, Any] | None = None
    figure_refs: list[dict[str, Any]] | None = None
    notes: str | None = None


class ExperimentRead(BaseModel):
    """返回给前端的实验记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_id: UUID
    title: str
    topic_plan_id: UUID | None
    status: str
    conditions: dict[str, Any]
    metrics: list[dict[str, Any]]
    metrics_key: dict[str, Any]
    figure_refs: list[dict[str, Any]]
    notes: str | None
    created_at: datetime
    updated_at: datetime


class ExperimentListResponse(BaseModel):
    """列表接口返回。"""

    items: list[ExperimentRead]
    total: int
