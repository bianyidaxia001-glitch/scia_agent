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
    generation_meta: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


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
    citation_pool: list[CitationPoolItem] = Field(default_factory=list)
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

