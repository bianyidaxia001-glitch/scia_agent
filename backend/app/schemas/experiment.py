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


# ---------- 对比（菜单 #6 右栏） ----------


class LiteratureMetricRead(BaseModel):
    """文献里抽到的一个数值。带 quote 供人工核对原文。"""

    metric: str = Field(..., description="规范指标名")
    matched_term: str = Field(..., description="原文命中的词")
    value: float = Field(..., description="文献中的数值")
    unit: str = Field(default="", description="单位")
    chunk_index: int = Field(..., description="所在分块序号，供定位原文")
    quote: str = Field(default="", description="原文片段，前端展示与核对用")


class CompareRow(BaseModel):
    """对比表的一行。"""

    metric: str
    mine: float | None = Field(default=None, description="我的实验值；无则为 null")
    literature_best: float | None = Field(default=None, description="文献中的最高值")
    literature: list[LiteratureMetricRead] = Field(default_factory=list)
    delta: float | None = Field(
        default=None, description="我的值 - 文献最高值；任一方缺失时为 null，不填 0"
    )
    delta_pct: float | None = Field(default=None, description="相对差值百分比")


class ComparedDocument(BaseModel):
    id: str
    title: str
    year: int | None = None
    chunk_count: int = 0
    metric_hits: int = 0


class ExperimentCompareResponse(BaseModel):
    """实验对比接口返回。"""

    record_id: str
    rows: list[CompareRow] = Field(default_factory=list)
    documents: list[ComparedDocument] = Field(default_factory=list)
    notes: list[str] = Field(
        default_factory=list, description="给用户看的提示，如「文献中未找到该指标」"
    )


class ExperimentCompareRequest(BaseModel):
    """可选指定要对比的文献；不传则自动取最近可见文献。"""

    document_ids: list[UUID] = Field(default_factory=list)


# ---------- 差距分析与建议（菜单 #6 底部） ----------


class AdviceItem(BaseModel):
    """单条建议。"""

    metric: str = Field(..., description="针对的指标名")
    gap_analysis: str = Field(..., description="差距分析，含具体数值")
    suggestion: str = Field(..., description="可操作的调整方向")
    confidence: str = Field(
        default="low", description="high / medium / low；low 表示仅供参考"
    )


class ExperimentAdviceResponse(BaseModel):
    """差距分析与建议接口返回。"""

    record_id: str
    skipped: bool = Field(
        default=False,
        description="无可比数据时为 True，此时未调用大模型，items 为空",
    )
    summary: str = Field(default="", description="整体结论")
    items: list[AdviceItem] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list, description="必须展示的提示")
    compared: ExperimentCompareResponse | None = Field(
        default=None, description="本次分析所基于的对比结果"
    )
