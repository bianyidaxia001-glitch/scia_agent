"""检索配置与检索日志的请求 / 响应模型（FR1.1 / FR1.2）。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.document import DocumentVisibility
from app.models.search import (
    BooleanLogic,
    ScheduleFrequency,
    SearchHitState,
    SearchRunStatus,
)
from app.schemas.document import DocumentPublic
from app.services.metadata.dedup import normalize_tags
from app.services.search import query_builder
from app.services.sources import enabled_sources

MIN_YEAR = 1800
MAX_YEAR = 2100
MAX_KEYWORDS = 20
MAX_SYNONYM_GROUPS = 10


def _clean_keywords(value: list[str]) -> list[str]:
    """清洗关键词：去空白、去空项，并要求至少一个。"""
    cleaned = [item.strip()[:64] for item in value if item and item.strip()]
    if not cleaned:
        raise ValueError("关键词不能为空")
    return cleaned


def _clean_synonyms(value: list[list[str]]) -> list[list[str]]:
    """清洗同义词组：丢弃空组。"""
    groups: list[list[str]] = []
    for group in value:
        cleaned = [item.strip()[:64] for item in group if item and item.strip()]
        if cleaned:
            groups.append(cleaned)
    return groups


def _clean_list(value: list[str]) -> list[str]:
    """清洗作者/期刊列表。"""
    return [item.strip()[:128] for item in value if item and item.strip()]


def _validate_sources(value: list[str]) -> list[str]:
    """校验检索源是否可用；需授权的源在此被明确拒绝。"""
    available = set(enabled_sources())
    unknown = [item for item in value if item not in available]
    if unknown:
        raise ValueError(
            "不支持的检索源："
            + "、".join(unknown)
            + f"；当前可用源为 {'、'.join(sorted(available))}"
            "（Web of Science / Scopus / CNKI / 万方 / 微信公众号需获得授权后方可启用）"
        )
    return value


class KeywordGroupBase(BaseModel):
    """关键词组公共字段。"""

    name: str = Field(min_length=1, max_length=128, description="关键词组名称")
    description: str | None = Field(default=None, max_length=500)
    keywords: list[str] = Field(min_length=1, max_length=MAX_KEYWORDS, description="关键词（各为一个词项组）")
    synonyms: list[list[str]] = Field(
        default_factory=list,
        max_length=MAX_SYNONYM_GROUPS,
        description="同义词组列表，组内为 OR 关系",
    )
    boolean_logic: BooleanLogic = Field(default=BooleanLogic.and_, description="词项组之间的组合逻辑")
    authors: list[str] = Field(default_factory=list, max_length=10, description="作者过滤")
    venues: list[str] = Field(default_factory=list, max_length=10, description="期刊/会议过滤")
    year_from: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    year_to: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    sources: list[str] = Field(min_length=1, max_length=8, description="目标检索源")
    schedule: ScheduleFrequency = Field(default=ScheduleFrequency.manual, description="检索频率")
    is_shared: bool = Field(default=False, description="是否共享给全部已审核会员")
    enabled: bool = Field(default=True)

    @field_validator("keywords")
    @classmethod
    def _v_keywords(cls, value: list[str]) -> list[str]:
        return _clean_keywords(value)

    @field_validator("synonyms")
    @classmethod
    def _v_synonyms(cls, value: list[list[str]]) -> list[list[str]]:
        return _clean_synonyms(value)

    @field_validator("authors", "venues")
    @classmethod
    def _v_list(cls, value: list[str]) -> list[str]:
        return _clean_list(value)

    @field_validator("sources")
    @classmethod
    def _v_sources(cls, value: list[str]) -> list[str]:
        return _validate_sources(value)

    @model_validator(mode="after")
    def _check_year_range(self) -> "KeywordGroupBase":
        if self.year_from and self.year_to and self.year_from > self.year_to:
            raise ValueError("起始年份不能晚于结束年份")
        return self


class KeywordGroupCreate(KeywordGroupBase):
    """新建关键词组。"""


class KeywordGroupUpdate(BaseModel):
    """更新关键词组（仅提交需要修改的字段）。"""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=500)
    keywords: list[str] | None = Field(default=None, max_length=MAX_KEYWORDS)
    synonyms: list[list[str]] | None = Field(default=None, max_length=MAX_SYNONYM_GROUPS)
    boolean_logic: BooleanLogic | None = None
    authors: list[str] | None = Field(default=None, max_length=10)
    venues: list[str] | None = Field(default=None, max_length=10)
    year_from: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    year_to: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    sources: list[str] | None = Field(default=None, max_length=8)
    schedule: ScheduleFrequency | None = None
    is_shared: bool | None = None
    enabled: bool | None = None

    @field_validator("keywords")
    @classmethod
    def _v_keywords(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _clean_keywords(value)

    @field_validator("synonyms")
    @classmethod
    def _v_synonyms(cls, value: list[list[str]] | None) -> list[list[str]] | None:
        return None if value is None else _clean_synonyms(value)

    @field_validator("authors", "venues")
    @classmethod
    def _v_list(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _clean_list(value)

    @field_validator("sources")
    @classmethod
    def _v_sources(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _validate_sources(value)


class KeywordGroupPublic(KeywordGroupBase):
    """关键词组对外表示。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    owner_display_name: str | None = None
    last_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    query_preview: str = Field(default="", description="规范化查询表达式预览")

    @classmethod
    def from_group(cls, group: Any, owner_display_name: str | None = None) -> "KeywordGroupPublic":
        data = cls.model_validate(group)
        data.owner_display_name = owner_display_name
        data.query_preview = query_builder.describe_query(group)
        return data


class KeywordGroupPage(BaseModel):
    """关键词组分页结果。"""

    total: int
    page: int
    page_size: int
    items: list[KeywordGroupPublic]


class SourceCapabilitiesPublic(BaseModel):
    """检索源能力矩阵。"""

    keywords: bool
    booleans: bool
    authors: bool
    venues: bool
    year_range: bool


class SourcePublic(BaseModel):
    """检索源信息。"""

    name: str
    label: str
    enabled: bool
    requires_auth: bool
    notes: str
    capabilities: SourceCapabilitiesPublic


class ConnectionTestResult(BaseModel):
    """连接测试结果。"""

    source: str
    label: str
    ok: bool
    message: str


class RunRequest(BaseModel):
    """触发检索（可临时覆盖目标源）。"""

    sources: list[str] | None = Field(
        default=None, max_length=8, description="留空则使用关键词组配置的目标源"
    )


class SearchRunPublic(BaseModel):
    """单源检索日志。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    batch_id: uuid.UUID
    group_id: uuid.UUID
    group_name: str | None = None
    source: str
    query_text: str
    applied_filters: dict[str, Any]
    status: SearchRunStatus
    error: str | None
    result_count: int
    new_count: int
    duration_ms: int | None
    field_completeness: dict[str, Any]
    started_at: datetime
    finished_at: datetime | None

    @classmethod
    def from_run(cls, run: Any, group_name: str | None = None) -> "SearchRunPublic":
        data = cls.model_validate(run)
        data.group_name = group_name
        return data


class RunResponse(BaseModel):
    """一次关键词组检索的结果（含各源日志与汇总字段完整率）。"""

    batch_id: uuid.UUID
    query_preview: str
    runs: list[SearchRunPublic]
    aggregate_completeness: dict[str, float] = Field(
        description="按结果数加权的字段完整率汇总（FR1.2 指标）"
    )
    message: str


class SearchRunPage(BaseModel):
    """检索日志分页结果。"""

    total: int
    page: int
    page_size: int
    items: list[SearchRunPublic]


class SearchHitPublic(BaseModel):
    """检索命中记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID
    group_id: uuid.UUID
    source: str
    external_id: str
    doi: str | None
    title: str
    authors: list[str]
    year: int | None
    venue: str | None
    abstract: str | None
    url: str | None
    relevance_score: float
    score_reason: str | None
    library_duplicate: bool
    state: SearchHitState
    document_id: uuid.UUID | None
    created_at: datetime


class SearchHitPage(BaseModel):
    """命中的分页结果。"""

    total: int
    page: int
    page_size: int
    items: list[SearchHitPublic]


class ImportHitsRequest(BaseModel):
    """把命中导入文献库。"""

    hit_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    tags: list[str] = Field(default_factory=list)
    visibility: DocumentVisibility = Field(default=DocumentVisibility.private)

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)


class ImportHitsResult(BaseModel):
    """导入结果。"""

    created: list[DocumentPublic]
    skipped: list[SearchHitPublic]
    message: str


class AutoImportStatus(BaseModel):
    """检索命中的自动入库状态（A-1）。

    刻意只暴露只读状态：开关与阈值由服务端环境变量控制，不给前端写入入口，
    避免"页面上点一下就把整批结果灌进文献库"这类不可逆操作。
    """

    enabled: bool = Field(description="自动入库是否已开启（服务端配置）")
    min_score: float = Field(description="纳入自动入库的最低相关性分数")
    max_hits: int = Field(description="单次自动入库的命中上限")
    pending: int = Field(default=0, description="当前用户尚待导入的命中总数")
    eligible: int = Field(default=0, description="其中达到分数阈值的条数")
    last_imported: int | None = Field(default=None, description="最近一次自动入库的实际入库数")
    last_at: datetime | None = Field(default=None, description="最近一次自动入库的时间")


class GlobalSearchHit(BaseModel):
    """一条全局搜索结果。

    只有 `id` / `kind` / `title` 三样是必需的 —— 其余都是让人能判断
    "要不要点进去"的补充信息，缺了也不该让整个结果失败。
    """

    kind: str = Field(description="实体类型：document / idea / experiment / …")
    id: str
    title: str
    subtitle: str = Field(default="", description="补充事实：年份·期刊 / 所属文献 / 研究方向")
    status: str | None = Field(
        default=None,
        description="原始状态或类别（未翻译）；前端 `constants/labels.ts` 负责中文",
    )
    route: str = Field(description="点击后跳转的前端路由")
    tier: int = Field(
        description="匹配档位：3=标题完全相同，2=前缀，1=包含。界面据此决定高亮强弱"
    )


class GlobalSearchResponse(BaseModel):
    """全局搜索响应。

    ## 为什么把 `query` 原样返回

    前端要能判断"这份结果对应的是不是我在输入框里打的字"。
    异步请求会乱序返回（打 `激` 的响应可能晚于 `激光` 到达），
    没有这个字段就会出现"输入框里是激光、列表是激的结果"。
    """

    hits: list[GlobalSearchHit]
    query: str = Field(description="本次结果对应的查询词（已 strip）")
    truncated: bool = Field(
        default=False,
        description="是否有某一类的命中超过上限。为 true 时界面提示「还有更多，去对应页面搜」",
    )
    kinds: dict[str, str] = Field(
        default_factory=dict, description="kind → 中文名，供前端渲染分组标签"
    )
    min_length: int = Field(default=2, description="有效查询的最短长度")
