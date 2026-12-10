"""论文撰写与修改（菜单 #9）的请求/响应模型。

## 命名说明

本文件叫 `paper.py`，与既有的 `schemas/topic.py`（文献主题聚类，属文献库功能）没有关系。
菜单 #1「科研选题」对应的表是 `topic_plans`，其 schema 在 `schemas/topic_plan.py`。

## 为什么章节内容单独出接口

章节正文可能上千字。列表接口若带上 content，一篇论文十章的响应就有几十 KB，
前端渲染章节树时只要标题，正文在点开某一章时再取。因此：
- `PaperSectionBrief`：只含标题/类型/顺序/字数，列表用；
- `PaperSectionPublic`：含 content，详情与保存后用。

## 素材来源的如实标注

`MaterialLevel` 记录这一章是「从文献摘要级信息中取到的」还是「模型推演的」。
现有 86 篇文献的分块只有标题+作者+摘要+关键词，没有正文，
因此 `results` 这类需要实验数据的章节必然是模型推演，接口会在生成元信息里写明，
前端也要显示提示 —— 不能让人以为模型读到了全文。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.paper import PaperStatus, SectionKind


class MaterialLevel(str, Enum):
    """某一章的素材来源层次。

    不是数据库字段，只出现在响应与 `generation_meta` 里，用于如实告知内容依据。
    """

    abstract_only = "abstract_only"  # 仅有标题/摘要/关键词级信息
    no_material = "no_material"  # 没有任何可用素材，纯模型推演
    user_provided = "user_provided"  # 用户自己写了提示或粘贴了材料


class PaperDraftCreateRequest(BaseModel):
    """新建论文草稿。"""

    title: str = Field(min_length=1, max_length=500, description="论文标题")
    topic_plan_id: uuid.UUID | None = Field(
        default=None, description="关联的选题方案 id，可空"
    )
    target_venue: str | None = Field(
        default=None, max_length=300, description="目标期刊或会议"
    )


class PaperDraftUpdateRequest(BaseModel):
    """修改论文草稿元信息（不含章节正文）。"""

    title: str | None = Field(default=None, min_length=1, max_length=500)
    status: PaperStatus | None = None
    target_venue: str | None = Field(default=None, max_length=300)
    #: 版式模板 key（B4-9）。合法性在 service 层校验后报 400：
    #: 用 `Literal` 的话 Pydantic 会报 422，而错误体里出现的是「字段不匹配」
    #: 这种技术描述 —— 用户看到的是「改个模板怎么报参数错误」。
    template_key: str | None = Field(default=None, max_length=32)
    #: 目标总字数（B4）。显式传 `0` 或负数会被拒 ——
    #: 「目标 0 字」在界面上是恒满的进度条，没有一个用户会想要那个。
    #: 想取消目标请传 `null`（Pydantic 区分「未传」与「传 null」靠 exclude_unset）。
    target_words: int | None = Field(default=None, ge=1, le=200000)


class PaperTemplatePublic(BaseModel):
    """一套版式模板的完整参数（B4-9）。

    ## 为什么把全部参数都给前端

    B4-10 的预览分屏要用同一份数值换算成 CSS。若前端只拿到「模板名」
    再自己写一套尺寸，两处必然分叉 —— 而分叉不报错：预览是 1.25 倍行距、
    导出的 Word 是 1.5 倍，用户照着预览排完发现页数不对。

    单位：长度 mm、字号与间距 pt。前端自行换算（`mm → px` 按 96dpi）。
    """

    key: str
    label: str
    description: str
    note: str = ""
    page_width_mm: float
    page_height_mm: float
    margin_top_mm: float
    margin_bottom_mm: float
    margin_left_mm: float
    margin_right_mm: float
    body_font_cn: str
    body_font_latin: str
    body_size_pt: float
    line_spacing: float
    first_line_indent_chars: float
    space_after_pt: float
    title_font_cn: str
    title_size_pt: float
    heading_font_cn: str
    heading_size_pt: float
    heading_space_before_pt: float
    heading_space_after_pt: float
    header_text: str
    footer_page_number: bool
    #: 版心宽度（= 页宽 − 左右边距）。前端算预览宽度时直接用，免得自己减
    content_width_mm: float


class PaperTemplatePage(BaseModel):
    """可选模板列表。"""

    items: list[PaperTemplatePublic] = Field(default_factory=list)
    #: 没设置过模板时用哪套 —— 前端据此在界面上标「默认」
    default_key: str


class PaperSectionBrief(BaseModel):
    """章节概要（列表用，不含正文）。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    section_kind: SectionKind
    title: str
    order_index: int
    revision: int
    char_count: int = Field(default=0, description="正文字符数，用于显示「尚未填写」")
    updated_at: datetime


class PaperSectionPublic(BaseModel):
    """章节完整内容。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    draft_id: uuid.UUID
    section_kind: SectionKind
    title: str
    order_index: int
    content: str
    revision: int
    is_complete: bool = Field(
        default=False, description="作者标记的「已定稿」（B3 大纲视图）"
    )
    generation_meta: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class PaperSectionVersionPublic(BaseModel):
    """一条章节历史版本（B4-8）。

    ## 为什么带 `content` 全文

    diff 要在客户端做（后端不知道用户手里正改到什么状态），所以两侧全文都得有。
    20 条 × 每章几千字 ≈ 一份 300 KB 的响应 —— 可接受，比「点一次看差异
    就等一次往返」好。列表上只显示字数与前 60 字预览，全文只给 diff 用。

    ## 为什么带 `revision`

    它让「第 5 版」这条历史能与界面上的版本号对上。**它不是校验依据** ——
    回滚不看它，只看用户点了哪一条。
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    content: str
    chars: int
    revision: int
    #: save / generate / renumber / restore。前端按标签表映射，未知值原样显示
    reason: str
    editor_id: uuid.UUID | None = None
    created_at: datetime


class PaperSectionVersionPage(BaseModel):
    """某章的版本历史（新→旧）。"""

    section_id: uuid.UUID
    items: list[PaperSectionVersionPublic] = Field(default_factory=list)
    #: 当前可回滚的总数（= len(items)，单独给出便于前端显示「共 N 版」）
    total: int


class PaperDraftPublic(BaseModel):
    """论文草稿（含章节概要列表，不含各章正文）。"""

    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    owner_id: uuid.UUID
    owner_display_name: str | None = None
    title: str
    topic_plan_id: uuid.UUID | None = None
    status: PaperStatus
    target_venue: str | None = None
    #: 版式模板 key（B4-9）。前端用它在「导出 Word」旁显示当前模板名
    template_key: str = "journal_cn"
    citation_pool: list[CitationPoolItem] = Field(default_factory=list)
    #: 目标总字数（B4）。None = 未设定，前端不显示进度条
    target_words: int | None = None
    created_at: datetime
    updated_at: datetime
    sections: list[PaperSectionBrief] = Field(default_factory=list)
    total_chars: int = Field(default=0, description="全文正文字数（不含参考文献）")


class CitationPoolItem(BaseModel):
    """引用池的一项。`formatted` 是加入时的 GB/T 7714 快照，不含 `[n]` 前缀。

    存快照而不是实时查库：文献被删后引用格式仍可复现，不会变成 `[2] （无题名）[J].`。
    """

    document_id: str
    cite_key: str = ""
    formatted: str = ""


class CitationAddRequest(BaseModel):
    """把一篇文献加入引用池。"""

    document_id: uuid.UUID


class CitationRemoveResult(BaseModel):
    """移除引用后的结果。`warnings` 提示正文里可能还有指向已移除文献的标记。"""

    draft: PaperDraftPublic
    warnings: list[str] = Field(default_factory=list)


class CitationRenumberResult(BaseModel):
    """重编号结果。`orphans` 是池里有、正文从未引用的项。"""

    draft: PaperDraftPublic
    citations: int = 0
    changed_sections: list[uuid.UUID] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    orphans: list[dict[str, Any]] = Field(default_factory=list)


class CitationReformatResult(BaseModel):
    """换引用样式的结果（A2）。

    `legacy` 是「池里没有字段快照、只能用加入时的 GB/T 7714 旧文本」的条目数。
    它大于 0 时界面必须提示 —— 否则用户以为整篇都换了，实际有几条没变。
    """

    draft: PaperDraftPublic
    style: str
    style_label: str
    updated: int = 0
    legacy: int = 0
    warnings: list[str] = Field(default_factory=list)


class CitationAuditResult(BaseModel):
    """引用完整性体检（A4）。

    - `dangling`：正文引了、池里没有（编号超出池范围）→ 引用的文献不存在
    - `orphans`：池里有、正文从未引用 → 列在参考文献里但没人引它
    """

    total_marks: int = 0
    total_pool: int = 0
    dangling: list[dict[str, Any]] = Field(default_factory=list)
    orphans: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PaperExportAvailability(BaseModel):
    """Word 导出能力自检。available=false 时前端应禁用按钮并显示 how_to_fix。"""

    available: bool
    reason: str = ""
    how_to_fix: str = ""
    section_count: int = 0
    body_chars: int = 0


class PaperDraftPage(BaseModel):
    """草稿分页结果。"""

    items: list[PaperDraftPublic] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


class PaperSectionUpsertRequest(BaseModel):
    """保存章节正文。`revision` 可选，用于乐观并发：不匹配则拒绝覆盖。

    不传 revision 表示强制覆盖（前端「我确定要保存」场景）。
    """

    content: str = Field(default="", description="章节正文")
    title: str | None = Field(default=None, max_length=300)
    expected_revision: int | None = Field(
        default=None, description="期望的当前版本号；不匹配返回 409"
    )


class PaperSectionsReorderRequest(BaseModel):
    """重排章节顺序（B2）。

    `section_ids` 必须**恰好覆盖**该稿的全部章节，不能多、不能少、不能重复。
    「只传变动的那几章」看起来更省，但那样后端无法判断用户到底想排成什么顺序 ——
    少传一章时要么当成「不动」（顺序可能不合法）要么当成「删掉」（更糟）。
    全量传入是唯一无歧义的表达。
    """

    section_ids: list[uuid.UUID] = Field(
        min_length=1, description="按新顺序排列的全部章节 id"
    )


class PaperSectionCompleteRequest(BaseModel):
    """标记/取消「已定稿」（B3 大纲视图）。"""

    is_complete: bool = Field(description="true = 已定稿，false = 退回草稿")


class PaperSectionGenerateRequest(BaseModel):
    """按章节生成。只生成一章，避免整篇一次生成超上下文。"""
    section_kind: SectionKind = Field(description="要生成的章节类型")
    instruction: str | None = Field(
        default=None,
        max_length=1000,
        description="额外要求，如「聚焦激光功率对孔隙率的影响」",
    )
    document_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description="取材的文献 id 列表；为空则取该用户可见的全部文献",
    )
    max_documents: int = Field(
        default=8, ge=1, le=30, description="最多取几篇文献的素材，控制 token"
    )


class PaperSectionGenerateResult(BaseModel):
    """章节生成结果。"""

    section: PaperSectionPublic
    material_level: MaterialLevel
    used_documents: list[dict[str, Any]] = Field(
        default_factory=list, description="实际取材的文献（id + 标题）"
    )
    notice: str = Field(
        default="",
        description="如实告知：这一章依据什么素材写成，哪些部分需要人工核实",
    )


class PaperGenerateAllRequest(BaseModel):
    """一键生成全部可生成章（依次调用，前端可逐个显示进度）。"""

    document_ids: list[uuid.UUID] = Field(default_factory=list)
    instruction: str | None = Field(default=None, max_length=1000)
    include_sections: list[SectionKind] = Field(
        default_factory=list, description="只生成这些章节；为空则生成全部可生成章"
    )


class PaperGenerateAllResult(BaseModel):
    """一键生成的汇总结果。"""

    draft_id: uuid.UUID
    generated: list[PaperSectionGenerateResult] = Field(default_factory=list)
    failed: list[dict[str, Any]] = Field(
        default_factory=list, description="失败的章节：[{section_kind, reason}]"
    )


# ---------------- C03 选中段落改写 ----------------


class RewriteMode(str, Enum):
    """改写模式。四种，与前端按钮一一对应。"""

    polish = "polish"  # 润色：保持原意，改顺句子
    shorten = "shorten"  # 缩写：压掉冗余，保留全部信息点
    expand = "expand"  # 扩写：补足论证/过渡，不新增事实
    academic = "academic"  # 换学术语气：去口语化、改被动/名词化


class PaperRewriteRequest(BaseModel):
    """选中一段做改写。**只产出候选文本，不落库** —— 采纳与否由前端决定。

    设计要点：改写不碰章节 version，也不改 content。因为「出结果」和「采纳」
    是两步：用户看到不满意的结果应该直接丢掉，不能让它污染正文（否则每点一次
    改写都算一次编辑，版本号乱涨、原文也回不去了）。
    """

    text: str = Field(
        min_length=1,
        max_length=4000,
        description="选中的原文。上限 4000 字，超长段落提示用户自己拆 —— "
        "整章改写走「生成这一章」，不是这里",
    )
    mode: RewriteMode = Field(description="改写模式")
    instruction: str | None = Field(
        default=None, max_length=500, description="额外要求，如「保留 [3] 这类引用标记」"
    )
    context: str | None = Field(
        default=None,
        max_length=2000,
        description="选段所在章节的开头一段，帮助模型判断语气；可为空",
    )


class PaperRewriteResult(BaseModel):
    """改写候选。"""

    original: str = Field(description="原文，回显给前端做对比")
    rewritten: str = Field(description="改写结果；模型没给出内容时为空串")
    mode: RewriteMode
    model: str = Field(default="", description="实际使用的模型名")
    notice: str = Field(default="", description="如实告知：做了什么、可能牺牲了什么")
    # 改写是「同一段话换说法」，不应该引入新事实。模型若报告新增了内容，
    # 这里如实带出来让用户自己判断要不要采纳。
    added_content: bool = Field(
        default=False, description="模型是否承认在改写中补入了原文没有的表述"
    )
    char_delta: int = Field(default=0, description="改写后字数 - 原文字数（中文按字符算）")

