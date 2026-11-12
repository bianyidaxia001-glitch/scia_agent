"""选题方案相关的 Pydantic 模型。"""

from pydantic import BaseModel, Field


class TopicPlanRequest(BaseModel):
    """用户提交的研究方向。"""

    direction: str = Field(..., min_length=1, description="研究方向，如：激光选区熔化工艺")
    doc_ids: list[str] = Field(default_factory=list, description="用户勾选的文献 id，可为空")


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
