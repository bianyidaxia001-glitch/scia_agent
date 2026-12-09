"""文献库的请求 / 响应模型（FR2.1 / FR2.2 / FR2.4）。"""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.document import DocumentSource, DocumentVisibility
from app.services.metadata.dedup import normalize_tags

MIN_YEAR = 1800
MAX_YEAR = 2100


class DocumentImportItem(BaseModel):
    """手工录入的单条元数据。"""

    title: str = Field(min_length=1, max_length=512)
    authors: list[str] = Field(default_factory=list, max_length=50)
    year: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    venue: str | None = Field(default=None, max_length=512)
    doi: str | None = Field(default=None, max_length=255)
    abstract: str | None = None
    keywords: list[str] = Field(default_factory=list, max_length=30)
    url: str | None = Field(default=None, max_length=1024)


class DocumentImportRequest(BaseModel):
    """导入请求。

    - source_type=doi：value 为 DOI，走 Crossref 官方 API 补全元数据；
    - source_type=link：value 为链接，仅做结构解析（不抓取页面）；
    - source_type=bibtex：value 为 BibTeX 文本，可含多条；
    - source_type=manual：使用 items 显式提供元数据。
    """

    source_type: DocumentSource
    value: str | None = None
    items: list[DocumentImportItem] = Field(default_factory=list, max_length=200)
    visibility: DocumentVisibility = DocumentVisibility.private
    tags: list[str] = Field(default_factory=list)
    #: 导入后归属的研究方向；不传 = 未分类（2026-11-22 文献库分区新增）
    project_id: uuid.UUID | None = None

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)


class DocumentUpdate(BaseModel):
    """编辑文献（仅提交需要修改的字段）。

    ## 为什么这里能改全字段（B3-1 / B3-8）

    原来只能改 title/authors/year/venue/doi/abstract/keywords/url/tags/visibility/starred，
    **卷期页根本没有对应的列**（迁移 0027 才加），所以「DOI 抽取错了」只能删了重导。
    现在补上 `volume` / `issue` / `pages` / `publisher` / `source`。

    ## `source` 为什么可写

    用户从 PDF 上传的文献，来源可能实际是 arXiv —— 明细面板里能改，
    比让他重导一遍省事。但**不提供从 `source_type` 反推**：那是两个口径（见模型注释）。

    ## 为什么 `exclude_unset` 是这套接口的生命线

    所有字段都可空，含义是「不传 = 不改」。若用 `exclude_none`，
    「把 DOI 清空」与「不改 DOI」会变成同一件事，用户就没法删掉一个错的 DOI。
    """

    title: str | None = Field(default=None, min_length=1, max_length=512)
    authors: list[str] | None = Field(default=None, max_length=50)
    year: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    venue: str | None = Field(default=None, max_length=512)
    doi: str | None = Field(default=None, max_length=255)
    abstract: str | None = None
    keywords: list[str] | None = Field(default=None, max_length=30)
    url: str | None = Field(default=None, max_length=1024)
    # 卷 / 期 / 页 / 出版方（B3-8）：GB/T 7714 要用，允许人工修正
    volume: str | None = Field(default=None, max_length=32)
    issue: str | None = Field(default=None, max_length=32)
    pages: str | None = Field(default=None, max_length=64)
    publisher: str | None = Field(default=None, max_length=255)
    source: str | None = Field(default=None, max_length=32)
    tags: list[str] | None = None
    visibility: DocumentVisibility | None = None
    is_starred: bool | None = None

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else normalize_tags(value)


class DocumentPublic(BaseModel):
    """文献条目对外表示。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    authors: list[str]
    year: int | None
    venue: str | None
    doi: str | None
    abstract: str | None
    keywords: list[str]
    url: str | None
    source_type: str
    #: 来源渠道（crossref / arxiv / pdf / ris…，B3-8）。与 source_type 不是一回事。
    source: str | None = None
    #: 卷 / 期 / 页 / 出版方（B3-8）。GB/T 7714 的期刊条目要用。
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    publisher: str | None = None
    metadata_confidence: float | None
    tags: list[str]
    is_starred: bool
    visibility: str
    owner_id: uuid.UUID
    #: 所属研究方向（S1 的分区）。为空表示「未分类」。
    #: 列表接口带 `project_id` 过滤参数，但**过滤生效不等于读模型有这个字段** ——
    #: 少了它前端无法显示「这篇属于哪个方向」，只能靠切换方向去猜（2026-11-22 功能测试发现）。
    project_id: uuid.UUID | None = None
    file_name: str | None
    file_size: int | None
    #: 有没有**可读取的**原文（2026-12-09）。等价于 `file_key` 非空。
    #:
    #: 为什么不让前端自己判 `file_name != null`：那样「有全文」的判据就有
    #: 第四份实现了（后端筛选、后端 stats、读取端点、前端各一份），
    #: 迟早对不上。后端给一个布尔，前端只负责显示。
    #:
    #: 默认 `False`：老测试构造 `DocumentPublic` 时不传它不该失败。
    has_file: bool = False
    #: 扫描版待识别（B3-29）。驱动列表里的「OCR 识别」按钮。
    #:
    #: 默认 `False` 而不是必填：老前端/老测试构造 `DocumentPublic` 时
    #: 不该因为多了个和它们无关的字段而失败。
    needs_ocr: bool = False
    #: OCR 进度：`None` / `pending` / `running` / `done` / `failed`。
    #: 与 `needs_ocr` 分开：失败之后 `needs_ocr` 仍是 true，
    #: 但界面上要显示「识别失败，可重试」而不是「识别」。
    ocr_status: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("authors", "keywords", "tags", mode="before")
    @classmethod
    def _ensure_list(cls, value: Any) -> list:
        return value or []


class DuplicateInfo(BaseModel):
    """重复/疑似重复文献提示。"""

    id: uuid.UUID
    title: str
    year: int | None
    reason: str = Field(
        description=(
            "判定依据：file_hash / doi / title_year（硬同，已跳过新建）；"
            "title_only / title_overlap（软同，仅提示、照常入库）"
        )
    )
    #: 软同（title_overlap）时的标题包含度；其它原因为 null。
    #: 给出来是为了让界面能说「标题相似度 0.98」而不是笼统的「疑似重复」。
    score: float | None = Field(default=None, description="标题包含度（仅 title_overlap）")
    owner_display_name: str | None = Field(
        default=None, description="上传者显示名（不暴露邮箱等隐私信息）"
    )
    is_owned_by_requester: bool = Field(description="是否为当前用户自己的文献")


class ImportResult(BaseModel):
    """导入/上传结果。重复条目不会被静默丢弃，一律在此显式返回。"""

    created: list[DocumentPublic]
    duplicates: list[DuplicateInfo]
    possible_duplicates: list[DuplicateInfo]
    message: str


class DocumentPage(BaseModel):
    """文献列表分页结果。"""

    total: int
    page: int
    page_size: int
    items: list[DocumentPublic]


class SuggestionItem(BaseModel):
    """自动补全的一条候选（B3-11）。

    只有三个字段，**故意不带摘要**：
    下拉高度有限，多一行摘要就少显示一条候选。前端选中后是「用完整标题再搜一次」，
    那一次搜索会拿到完整数据，这里不需要。
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    year: int | None


class SuggestionList(BaseModel):
    """自动补全结果。"""

    items: list[SuggestionItem]


class MergeRequest(BaseModel):
    """合并重复文献：把 source_ids 合并进路径中的目标文献。"""

    source_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)


class MergeResult(BaseModel):
    """合并结果。"""

    target: DocumentPublic
    merged_ids: list[uuid.UUID]
    message: str


class AttachmentPublic(BaseModel):
    """一个附件（B3-5）。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    #: fulltext / supplement / dataset / letter / note / other
    kind: str
    filename: str
    size: int | None = None
    content_type: str | None = None
    uploaded_by: uuid.UUID | None = None
    created_at: datetime


class AttachmentList(BaseModel):
    """某篇文献的附件清单。"""

    document_id: uuid.UUID
    items: list[AttachmentPublic] = Field(default_factory=list)
    #: 有没有原文。前端据此决定「打开原文」按钮是否可点 ——
    #: 不要让它自己从 items 里推（推错了就是「点了 404」）
    has_fulltext: bool = False


class DocumentFulltextResult(BaseModel):
    """原文补挂结果：文献、重建后的分块数、是否替换了旧原文。"""

    document: DocumentPublic
    chunks: int
    replaced: bool


class OcrResultOut(BaseModel):
    """OCR 识别结果（B3-29）。

    ## 为什么把 warns / 页数明细都返回

    识别是**有损**操作：双栏会串行、表格会被读成逐行文字、整页插图识别不出。
    只返回「成功」会让用户以为全文都对了，而实际搜出来的句子可能语序混乱。
    把这些如实返回，前端才能在结果区展示「注意：双栏可能串行」这类提示。

    `pages_failed` 列出识别不出内容的页（整页插图、空白页、渲染失败）。
    它们是**页码**（从 1 开始），用户可以直接翻过去看是哪种情况。
    """

    document: DocumentPublic
    #: 重建后的分块数。为 0 说明识别出的文本太短，不足以切块
    chunks: int
    pages_total: int
    pages_ok: int
    pages_failed: list[int] = []
    #: 是否因单次上限被截断
    truncated: bool = False
    remaining_pages: int = 0
    #: 已知限制与本次的特殊情况（双栏串行、超上限等）
    warnings: list[str] = []


class DuplicateEvidence(BaseModel):
    """一条去重判定依据。

    `code` 是机器判据，`detail` 是给人看的一句话 —— 两者都要，
    因为界面不能直接翻译 code（「file_hash」翻成「文件指纹」还是「文件相同」，
    翻译表迟早和判定逻辑漂移），而只给 code 用户又看不懂。
    """

    code: str = Field(description="file_hash / same_title / similar_title")
    detail: str
    score: float | None = Field(default=None, description="标题相似度，仅在 similar_title 时有值")


class DuplicateCandidate(BaseModel):
    """一组疑似重复里的一条文献。字段够用户判断"该留哪条"，不含正文。"""

    id: uuid.UUID
    title: str
    year: int | None
    venue: str | None
    doi: str | None
    has_file: bool = Field(description="是否已挂原文；合并时文件跟着保留项走")
    file_size: int | None
    created_at: datetime | None
    owner_display_name: str | None = Field(
        default=None, description="上传者显示名；admin 视角下用于区分不同人的库"
    )
    recommended: bool = Field(description="是否为系统推荐保留的那条（依据见 services/dedup_scan.py）")


class DuplicateGroup(BaseModel):
    """一组疑似重复。`key` 稳定（组内最小 id），刷新后不变。"""

    key: str
    documents: list[DuplicateCandidate]
    evidence: list[DuplicateEvidence]
    keep_id: uuid.UUID = Field(description="推荐保留的那条")


class DuplicateScanResponse(BaseModel):
    """全库扫描结果。

    `scanned` / `truncated` 必须一起看：截断时「没发现重复」不是结论，
    只说明这一批里没有。把它们放进响应而不是日志，是因为界面上要写这句话。
    """

    groups: list[DuplicateGroup]
    scanned: int = Field(description="本次实际扫描的文献数")
    truncated: bool = Field(description="是否因为超过上限而只扫了一部分")
    threshold: float = Field(description="标题相似度阈值（本次生效的值）")


class DossierExportRequest(BaseModel):
    """阅读材料包导出（C3）：文献 + 摘录 + 领域标注。"""

    document_ids: list[uuid.UUID] = Field(
        min_length=1, max_length=200, description="要导出的文献 id，顺序即导出顺序"
    )
    format: Literal["markdown", "docx"] = Field(
        default="markdown", description="markdown 给能直接读的人；docx 给要交材料的人"
    )
    title: str = Field(
        default="阅读材料包", max_length=80, description="导出件标题（也用于文件名）"
    )
    include_abstracts: bool = Field(
        default=False,
        description="是否附带摘要。默认否：一篇摘要 500~1500 字，200 篇会到 30 万字",
    )
    include_notes: bool = Field(default=True, description="是否附带我的摘录")
    include_defects: bool = Field(
        default=True, description="是否附带领域标注（缺陷抽取结果）"
    )
