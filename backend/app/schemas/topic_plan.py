"""选题方案相关的 Pydantic 模型。"""

from typing import Literal

from pydantic import BaseModel, Field

# 三个维度固定，key 与 topic_plans.dimensions 的写法一致
DimensionKey = Literal["policy", "market", "pain_point"]

DIMENSION_LABELS: dict[str, str] = {
    "policy": "政策",
    "market": "市场",
    "pain_point": "社会痛点",
}


class TopicPlanRequest(BaseModel):
    """用户提交的研究方向。"""

    direction: str = Field(..., min_length=1, description="研究方向，如：激光选区熔化工艺")
    doc_ids: list[str] = Field(default_factory=list, description="用户勾选的文献 id，可为空")


class PlanDimension(BaseModel):
    """单个维度的分析条目。

    `source` 决定页面上打什么标：literature 给绿色「文献支撑」，
    model_inferred 给琥珀色「模型推演」。这是项目对甲方的承诺，不能含糊。
    """

    text: str = Field(..., description="该维度的分析内容，2-4 句")
    source: Literal["literature", "model_inferred"] = Field(
        default="model_inferred",
        description="literature=来自文献可溯源；model_inferred=模型推演需人工核实",
    )
    document_id: str | None = Field(
        default=None,
        description="source=literature 时指向引用的文献 id；推演时为空",
    )


class TopicPlanItem(BaseModel):
    """单个选题方案。"""

    id: str | None = Field(
        default=None,
        description="落库后的方案 id；用于「选定 / 放弃」与带入实验。生成失败时为空",
    )
    status: str = Field(
        default="generated",
        description="方案状态：generated / exploring / chosen / discarded",
    )
    title: str = Field(..., description="选题标题")
    reason: str = Field(..., description="推荐依据说明")
    tag: str = Field(..., description="领域标签")
    year: int | None = Field(default=None, description="相关年份，可为空")
    doc_ids: list[str] = Field(default_factory=list, description="依据出处：引用的文献 id")
    dimensions: dict[str, PlanDimension] = Field(
        default_factory=dict,
        description='政策 / 市场 / 社会痛点三维度，形如 {"policy": {...}, "market": {...}}',
    )
    needs_verification: bool = Field(
        default=True,
        description="是否含模型推演内容（任一维度为 model_inferred 即为 true）",
    )


class TopicPlanResponse(BaseModel):
    """选题生成接口的返回体。"""

    batch_id: str | None = Field(
        default=None,
        description="本次生成批次 id。同一批的 3 个方案共享，用于「换一批」后翻回上一批",
    )
    plans: list[TopicPlanItem] = Field(..., description="选题方案列表")
    disclaimer: str = Field(
        default="政策与市场信息为模型推演，需人工核实",
        description="硬性免责标注，前端必须展示",
    )


class TopicPlanBatch(BaseModel):
    """一次生成产生的整批方案（读历史时的最小分组单位）。"""

    batch_id: str = Field(..., description="批次 id")
    direction: str = Field(..., description="当时输入的研究方向")
    created_at: str = Field(..., description="生成时间（ISO 8601）")
    plans: list[TopicPlanItem] = Field(..., description="该批次的方案，按 seq 排序")


class TopicPlanHistory(BaseModel):
    """历史选题方案（按批次分组，最新在前）。"""

    total_batches: int = Field(..., description="该用户累计生成过多少批")
    batches: list[TopicPlanBatch] = Field(..., description="当前页的批次列表")
