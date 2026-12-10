"""实验记录相关的 Pydantic 模型（菜单 #6 左栏）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

STATUS_VALUES = ("planning", "running", "finished", "failed")


class MetricItem(BaseModel):
    """单条指标：名称、数值、单位，以及可选的离散度（D3）。

    ## 为什么 `sd` / `n` 是可选的、且不进入 `metrics_key`

    `metrics_key` 是对比页做等值匹配用的扁平 `{名称: 数值}`，它只该有**一个**值。
    把 `sd` 塞进去会让 `{"致密度": 99.2, "致密度_sd": 0.4}` 这种键出现，
    而对比页按名称匹配时会开始匹配到 `_sd` 结尾的假指标。

    所以离散度只留在 `metrics` 这个完整结构里，`metrics_key` 仍然只有主值。

    ## `n` 为什么也必填才能算 SEM / CI

    SEM = sd / sqrt(n)。没有 n 就只能画 SD。95%CI ≈ 1.96 × SEM（大样本近似），
    同样要 n。缺 n 时前端把 SEM / CI 两个选项禁用掉并说明原因 ——
    比用 n=1 硬算出一个和 SD 一样长的"置信区间"诚实。

    ## 为什么 sd 用 `ge=0` 校验

    标准差不可能为负。收到负数说明前端或调用方算错了，静默接受会让误差线
    画到负方向，而那看起来像"数据有负的离散度"，没人会想到是输入错误。
    """

    name: str = Field(..., min_length=1, description="指标名，如「抗拉强度」")
    value: float | str = Field(..., description="数值或文本值")
    unit: str | None = Field(default=None, description="单位，如 MPa")
    #: 标准差。为空表示这个指标没有重复测量、不画误差线
    sd: float | None = Field(default=None, ge=0, description="标准差（重复测量的离散度）")
    #: 样本量。SEM 与 95%CI 需要它；只画 SD 时可以不填
    n: int | None = Field(default=None, ge=1, le=10000, description="样本量 n")


# ---------- 结构化区块（B5-20） ----------
#
# 四个分页（概览 / 过程 / 结果 / 附件）里各放若干区块。区块类型四种：
#
# - `text`   自由文本（目的、现象、结论）
# - `table`  小型数据表（工艺参数记录、回归结果）
# - `metrics` **系统块**：渲染记录自身的 `metrics`，不存内容副本
# - `files`  **系统块**：渲染记录自身的 `figure_refs`（B5-21 之后再加附件）
#
# 后两种为什么「不存内容」：`metrics` 已经被对比页、差距分析、图表回传三处消费，
# 附件也被回传链路引用。若区块里再存一份副本，就出现两个真相 ——
# 改了一处另一处不动，而界面上看不出哪份是准的。

SectionTab = Literal["overview", "process", "results", "files"]
SectionType = Literal["text", "table", "metrics", "files"]


class SectionContent(BaseModel):
    """区块内容。按类型只用其中一部分，其余留空。"""

    text: str = Field(default="", max_length=20000, description="text 类型的正文")
    columns: list[str] = Field(
        default_factory=list, max_length=8, description="table 类型的表头（≤8 列）"
    )
    rows: list[list[str]] = Field(
        default_factory=list, max_length=200, description="table 类型的数据行（≤200 行）"
    )


class ExperimentSection(BaseModel):
    """一个结构化区块。

    ## 为什么 `title` 允许为空

    新建区块时用户第一件事是填内容，不是起标题。空标题由服务端按类型补一个
    默认名（「文本」「数据表」…），前端就不用为了「凑一个标题」拦住保存。
    """

    id: str = Field(default="", max_length=32, description="区块标识，留空由服务端补")
    tab: SectionTab = Field(default="overview", description="归属分页")
    title: str = Field(default="", max_length=60, description="区块标题")
    type: SectionType = Field(default="text", description="text/table/metrics/files")
    content: SectionContent = Field(default_factory=SectionContent)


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
    # 新建时就能带模板区块：前端「套用模板」不必先建后补一次 PATCH
    sections: list[ExperimentSection] = Field(
        default_factory=list, description="结构化区块（B5-20）"
    )


# ---------- 执行步骤（B5-19） ----------


class ExperimentStep(BaseModel):
    """执行步骤的一条。

    ## 为什么带 `id`

    勾选要能对上「哪一步」。按下标匹配时，删掉第 2 步会让原第 3 步的下标变成 2，
    它拿到的 `done_at` 是第 2 步的完成时间 —— 界面看不出异常，只是一个时间
    被记到了另一件事上。`id` 由服务端在转方案/新增时补，前端只负责原样回传。

    ## 为什么 `done_at` 不是前端写的

    前端时钟不可信。服务端只判断「done 从 false 变 true 就打时间」，
    其余情况一律忽略传入值 —— 见 `services/experiment_steps.normalize_steps`。
    """

    id: str = Field(default="", max_length=32, description="步骤标识，留空由服务端补")
    text: str = Field(..., min_length=1, max_length=300, description="要做什么")
    done: bool = Field(default=False, description="是否已完成")
    done_at: datetime | None = Field(
        default=None, description="完成时间；由服务端写入，前端传了也会被覆盖"
    )
    note: str | None = Field(default=None, max_length=500, description="补充说明/判据")


class ExperimentStepsPayload(BaseModel):
    """整份替换步骤列表。

    为什么整份替换而不是「单步勾选」接口：勾选、改名、增删、调整 note 都是
    同一类操作，五个接口会带来五处权限校验与五套时间逻辑。整份替换只有一个
    写入口，`done_at` 的判定也只在一个函数里。
    """

    steps: list[ExperimentStep] = Field(default_factory=list, max_length=50)


class StepsFromPlanPayload(BaseModel):
    """把某条实验方案转成步骤。"""

    plan_id: UUID = Field(..., description="experiment_plans.id")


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
    sections: list[ExperimentSection] | None = Field(
        default=None, description="结构化区块（B5-20）。整份替换"
    )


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
    steps: list[dict[str, Any]] = Field(default_factory=list, description="执行步骤（B5-19）")
    sections: list[dict[str, Any]] = Field(
        default_factory=list, description="结构化区块（B5-20）"
    )
    revisions: list[dict[str, Any]] = Field(
        default_factory=list, description="修改留痕（B5-22），时间正序"
    )
    created_at: datetime
    updated_at: datetime

    @field_validator("revisions", mode="before")
    @classmethod
    def _revisions_never_none(cls, value: Any) -> Any:
        return value or []

    @field_validator("sections", mode="before")
    @classmethod
    def _sections_never_none(cls, value: Any) -> Any:
        return value or []

    @field_validator("steps", mode="before")
    @classmethod
    def _steps_never_none(cls, value: Any) -> Any:
        """`steps` 永远给数组，不给 null。

        迁移把存量行填成了 `[]`（NOT NULL + server_default），但「库里出现 NULL」
        仍有两条路：手工修库、以及将来某次迁移写漏 default。
        返回 null 会让前端 `.length` 直接崩在渲染里，而这里一行就堵住了。
        """
        return value or []


class ExperimentAttachmentRead(BaseModel):
    """一份附件（B5-21）。

    **不含 URL**：URL 由前端按 `id` + `record_id` 拼。
    存进响应里会在换部署前缀（如 `/scia/`）后失效 ——
    与 `FigureRef` 同一条口径（见 `api/experiments.ts` 的注释）。
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    record_id: UUID
    filename: str
    size: int
    content_type: str | None
    kind: str
    created_at: datetime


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


class LineageDocument(BaseModel):
    """追溯链里的一篇文献（B5-23）。只带够认出来的字段。"""

    id: str
    title: str
    year: int | None = None
    venue: str | None = None
    #: 是否还能打开（被删/无权限时 false，前端显示成灰色并提示）
    available: bool = True


class LineageFigure(BaseModel):
    """追溯链里的一张图。"""

    key: str
    name: str
    #: 见 `services/experiment_figure._build_derived_from`。
    #: 老数据可能没有这个键（B5-23 之前的图），此时为空 dict。
    derived_from: dict[str, Any] = Field(default_factory=dict)


class ExperimentLineage(BaseModel):
    """一条实验记录的完整来源链（B5-23）。

       文献 + 选题方案 → 实验步骤 → 指标 → 图表

    ## 为什么单独一个接口，而不是塞进 `ExperimentRead`

    追溯是**低频动作**（写方法部分、答辩前核对「这张图哪来的」），
    而 `ExperimentRead` 每次列表/详情都会返回。把文献与方案塞进去，
    等于每次读记录都多两次 join —— 为 1% 的场景付 100% 的代价。

    ## `documents` 可能少于图里记的 `source_doc_ids`

    文献被删或变成不可见时，这里查不到它。**如实少给，不编一个占位标题**：
    用户看到「3 篇里只有 2 篇能打开」才会去查第三篇怎么了；
    补个「（已删除）」反而让他以为记录还在。
    """

    record_id: str
    record_title: str
    status: str
    #: 选题方案（可能为空：允许先做实验后补关联）
    topic_plan_id: str | None = None
    topic_plan_title: str | None = None
    documents: list[LineageDocument] = Field(default_factory=list)
    figures: list[LineageFigure] = Field(default_factory=list)
    #: 给用户看的提示，如「有 1 篇来源文献已不可见」
    notes: list[str] = Field(default_factory=list)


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
