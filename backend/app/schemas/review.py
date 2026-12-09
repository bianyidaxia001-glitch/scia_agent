"""文献综述的请求 / 响应模型（FR2.5）。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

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
    #: 抽取表的列（B4-1）。留空 = 方法 / 样本 / 结论 / 局限。
    #:
    #: 上限 6：再多就横向滚动了，而「横向滚动」与「一眼横向比完」在阅读理解上
    #: 是两件事 —— 后者才是抽取表存在的理由。单列 12 字上限同理
    #: （列头会撑爆一屏的三分之一）。
    dimensions: list[str] = Field(
        default_factory=list,
        max_length=6,
        description="抽取表的维度（表格的列）。留空用默认的 方法/样本/结论/局限",
    )

    @field_validator("dimensions")
    @classmethod
    def _check_dimensions(cls, value: list[str]) -> list[str]:
        """去空白、挡超长、挡重复。

        重复维度不静默去掉：两列同名时用户会看到「方法 / 方法」，
        而表里只剩一列 —— 与其让他猜，不如直接报错。
        """
        cleaned: list[str] = []
        for item in value:
            text = str(item).strip()
            if text == "":
                continue
            if len(text) > 12:
                raise ValueError(f"维度名最长 12 个字符：「{text}」")
            if text in cleaned:
                raise ValueError(f"维度「{text}」重复了")
            cleaned.append(text)
        return cleaned


class SectionSource(BaseModel):
    """一节正文依据的那一行（B4-4）。

    `via` 说明这条依据是怎么来的：
    - `declared`：模型自己回 `used_rows` 声明的；
    - `cited`：正文里引用了该篇的 `[K#]` 推出来的；
    - `both`：两者都有（最可信）。
    """

    document_id: str
    title: str
    row_number: int = Field(description="该文献在抽取表里的行号（1 起）")
    via: str = "declared"


class ReviewSection(BaseModel):
    """综述章节。"""

    heading: str
    content: str
    citations: list[str] = Field(default_factory=list)
    #: 这一节依据的表格行（B4-4）。表格不可用时为空
    used_documents: list[SectionSource] = Field(default_factory=list)
    #: 正文引用了本节没提供给它的编号（模型在编）—— 非空要提醒用户核对
    out_of_scope_keys: list[str] = Field(default_factory=list)
    #: 本节可用但没用到的行号（说明「给了 8 行只用了 2 行」）
    row_pool: list[int] = Field(default_factory=list)
    #: 这一节的版本号（B4-5）。保存时回传它做乐观锁；老数据没有 → 1
    revision: int = Field(default=1, description="乐观锁版本号，保存时回传")


class ReviewCitation(BaseModel):
    """引用条目（可定位回原文片段）。"""

    key: str
    #: 读者可见的引用序号（B4-6b）。按**正文首次出现顺序**编号，不是 `K` 序号 ——
    #: 与 Word / LaTeX / CSV 导出用的是同一份映射（`review_export.citation_numbering`），
    #: 所以屏幕上的 `[3]` 与导出的 Word 里第 3 条是同一篇文献。
    #:
    #: 为什么由后端算而不是前端算：两处各算一遍，规则迟早分叉，
    #: 而分叉的表现是「屏幕上和导出的编号对不上」，没有任何报错。
    #: 老数据 / 未登记的键为 `None`，前端回落到显示原 `key`（`K9`）。
    number: int | None = Field(default=None, description="读者可见的引用序号（从 1 起）")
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
    #: 旧的「对比表」（模型自定行列）。B4-1 之后新生成的综述不再产出它，
    #: 但历史综述里有 —— 保留字段，前端有就显示，没有就不显示。
    comparison_table: dict[str, Any] | None = None
    #: 「文献 × 维度」抽取表（B4-1）。**主视图**，结构见 services/review_extract.py。
    extraction_table: dict[str, Any] | None = Field(
        default=None,
        description=(
            "抽取表：dimensions（列）、rows（行，每行一篇文献）、"
            "summary（ok/unsourced/not_reported/edited/cleared 计数）、"
            "status（ok 或 unavailable）"
        ),
    )
    #: 抽取表被人工改过多少笔（B4-2）。列表页不返回，只有详情带 —— 它要一次 count 查询。
    extraction_edits_total: int = Field(default=0, description="人工修改笔数")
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
    #: `per_section` = 分节撰写（B4-4），章节才有 `used_documents`。
    #:
    #: **前端靠它决定要不要提示「本节没有依据」**：老综述（一次生成的）根本没有
    #: 追溯数据，对它报警是假阳性 —— 而 `used_documents` 一律是 `[]`，
    #: 单看章节字段分不出「没记录」和「记录了但为空」。
    generation_mode: str | None = Field(default=None, description="per_section 或 None（老数据）")
    #: 整篇版本号（B4-7）。整篇保存时回传做乐观锁；节级保存（B4-5）也会把它 +1。
    #:
    #: **为什么整篇用一个号而不是每节一个**：整篇保存会增删节，下标整体错位，
    #: 节级版本号要配稳定 id 才能对上。而整篇编辑的语义本来就是
    #: 「用我看到的这一整篇覆盖服务端那一整篇」，一个号恰好表达这件事。
    doc_revision: int = Field(default=1, description="整篇版本号，整篇保存时回传做乐观锁")


class SectionUpdateInput(BaseModel):
    """整篇保存时的一节（B4-7）。

    `old_index` 是**节的身份**：进入编辑时它原来排第几个。
    删节、重排之后靠它把「依据表行 / 可用行池」这些不可编辑字段接回去 ——
    按新下标取会串（删掉第 2 节，原第 3 节的依据会被第 2 节拿走）。
    """

    old_index: int | None = Field(
        default=None,
        description="原来是第几节（0 起）；null = 这次新加的一节（没有表格依据）",
    )
    heading: str = Field(max_length=200)
    content: str


class TimelineInput(BaseModel):
    """时间线一条（B4-7）。"""

    year: int | None = None
    event: str = Field(max_length=2000)


class ReviewDocumentUpdate(BaseModel):
    """整篇保存（B4-7）。

    `sections` 是**完整的新状态**，不是补丁：缺的节视为删除。
    这样前端不用区分「改」「删」「加」三种请求，数组本身就是答案。
    """

    title: str | None = Field(default=None, max_length=256)
    #: 不加 `min_length=1`：空数组交给服务层报「至少要保留一节」——
    #: Pydantic 那句「请求参数校验失败」对用户没有任何指导意义
    sections: list[SectionUpdateInput]
    research_gaps: list[str] | None = Field(
        default=None, description="整块替换；不传 = 保持原样"
    )
    timeline: list[TimelineInput] | None = Field(
        default=None, description="整块替换；不传 = 保持原样"
    )
    revision: int | None = Field(
        default=None, description="进去编辑时的 doc_revision；不一致返回 409"
    )


class ReviewVersionPublic(BaseModel):
    """一版快照的概要（列表用，不带整篇 JSON）。"""

    id: uuid.UUID
    title: str
    reason: str
    section_count: int
    chars: int
    revision: int
    created_at: datetime


class ReviewVersionPage(BaseModel):
    items: list[ReviewVersionPublic] = Field(default_factory=list)
    total: int = 0
    max_versions: int = 20


class ExtractionCellUpdate(BaseModel):
    """改抽取表的一格（B4-2）。

    只有 `text` 是用户输入，其余是定位：
    `document_id` 说哪一行，`dimension` 说哪一列 —— 与表格的二维坐标一一对应。

    **没有 `status` 字段**：状态由服务端根据「改完是不是空的」推导。
    让前端传状态会出现「传了 ok、内容却是空的」这种自相矛盾的格子，
    而服务端没法判断该信哪个。
    """

    document_id: uuid.UUID
    dimension: str = Field(min_length=1, max_length=12)
    text: str = Field(
        default="",
        max_length=500,
        description="新的单元格文本；空串表示人工清空（与「原文未写」不是一回事）",
    )


class ExtractionCellResult(BaseModel):
    """改一格之后的返回值：新单元格 + 重算的概览 + 记录条数。"""

    cell: dict[str, Any]
    summary: dict[str, int]
    edits_total: int


class ExtractionEditPublic(BaseModel):
    """一条修改记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    dimension: str
    old_text: str
    new_text: str
    old_status: str
    new_status: str
    editor_display_name: str | None = None
    created_at: datetime


class ExtractionEditPage(BaseModel):
    """修改记录列表。"""

    items: list[ExtractionEditPublic]
    total: int


class SectionUpdateRequest(BaseModel):
    """改一节正文（B4-5）。

    `revision` 可选：带上就做乐观锁校验（两个标签页改同一节时后保存的会 409）。
    **推荐带上** —— 不带等于「无条件覆盖」，而前端本来就拿得到这个值。
    """

    content: str = Field(min_length=1, max_length=20000, description="新的章节正文")
    revision: int | None = Field(
        default=None,
        ge=1,
        description="前端读到的这一节版本号；不匹配 → 409 SECTION_REVISION_CONFLICT",
    )


class SectionUpdateResult(BaseModel):
    """保存结果：新的一节 + 重算后的校验摘要。"""

    section: ReviewSection
    revision: int
    citation_check: CitationCheckPublic
    traceable_rate: float | None = None


class ReviewPage(BaseModel):
    """综述分页结果。"""

    total: int
    page: int
    page_size: int
    items: list[ReviewPublic]


class ExcerptTarget(BaseModel):
    """一份综述里，这篇文献能追加到哪几个维度（A2，2026-12-09）。"""

    review_id: uuid.UUID
    review_title: str
    #: 该文献在这份综述抽取表里的行标题（通常与文献标题一致，但可能被人工改过）
    document_title: str
    #: 可选维度。顺序与表格列序一致，前端不要自己排
    dimensions: list[str]
    #: 每个维度当前有多少字 —— 前端据此提示「快满了」，避免用户点了才发现超限
    dimension_chars: dict[str, int]


class ExcerptAppend(BaseModel):
    """把一段摘录追加到抽取表某一格。

    ## 为什么不复用 `ExtractionCellUpdate`

    两者语义不同：那个是**覆盖**（用户在编辑格里直接改写），
    这个是**追加**（用户读原文时把一段话补进去）。

    复用一个 schema 会让服务端分不清"用户把整格替换成这一句话"和
    "用户想在这一格里再加一句"——前者会静默丢数据。
    """

    review_id: uuid.UUID
    document_id: uuid.UUID
    dimension: str = Field(min_length=1, max_length=12)
    excerpt: str = Field(
        min_length=1,
        max_length=500,
        description="要追加的摘录正文（不含出处标注，出处由服务端按文献补）",
    )
    #: 可选：来源笔记 id，仅用于前端定位，不参与去重
    note_id: uuid.UUID | None = Field(
        default=None, description="这段摘录来自哪条笔记（不参与去重，只做溯源）"
    )
