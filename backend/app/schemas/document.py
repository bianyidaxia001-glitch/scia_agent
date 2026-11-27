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
    """编辑文献（仅提交需要修改的字段）。"""

    title: str | None = Field(default=None, min_length=1, max_length=512)
    authors: list[str] | None = Field(default=None, max_length=50)
    year: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    venue: str | None = Field(default=None, max_length=512)
    doi: str | None = Field(default=None, max_length=255)
    abstract: str | None = None
    keywords: list[str] | None = Field(default=None, max_length=30)
    url: str | None = Field(default=None, max_length=1024)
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
    reason: str = Field(description="重复判定依据：file_hash / doi / title_year")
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


class MergeRequest(BaseModel):
    """合并重复文献：把 source_ids 合并进路径中的目标文献。"""

    source_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)


class MergeResult(BaseModel):
    """合并结果。"""

    target: DocumentPublic
    merged_ids: list[uuid.UUID]
    message: str


class DocumentFulltextResult(BaseModel):
    """原文补挂结果：文献、重建后的分块数、是否替换了旧原文。"""

    document: DocumentPublic
    chunks: int
    replaced: bool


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
