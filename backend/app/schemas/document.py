"""文献库的请求 / 响应模型（FR2.1 / FR2.2 / FR2.4）。"""

import uuid
from datetime import datetime
from typing import Any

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
