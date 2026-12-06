"""检索源的统一契约（FR1.2）。

合规约束：所有适配器只能调用各平台**官方公开 API**，禁止页面抓取。
需要机构授权的源（Web of Science、Scopus、CNKI、万方）不实现抓取，统一在注册表中标记为
「需授权」并在调用时给出明确错误，避免任何绕过授权条款的行为。
"""

from dataclasses import dataclass, field
from typing import Protocol

import httpx

from app.core.config import get_settings


@dataclass(slots=True)
class SourceRecord:
    """各源返回结果归一化后的文献记录。"""

    external_id: str
    title: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    abstract: str | None = None
    url: str | None = None


@dataclass(slots=True)
class SourceCapabilities:
    """该源支持的过滤能力。

    用于如实记录「哪些过滤条件真正生效」——不支持的条件不会被静默忽略，
    而是写入 SearchRun.applied_filters 供人工核对。
    """

    keywords: bool = True
    booleans: bool = True
    authors: bool = False
    venues: bool = False
    year_range: bool = False
    #: 是否支持**按字段限定**检索（B3-20）。arXiv 有 `ti:` / `abs:` / `au:`，
    #: Crossref 只有书目级 `query.bibliographic` —— 不支持的源不假装支持，
    #: 由调用方走后置过滤，并在 `applied_filters` 里写明。
    field_scopes: bool = False


@dataclass(slots=True)
class SourceMeta:
    """源的描述信息。"""

    name: str
    label: str
    capabilities: SourceCapabilities
    requires_auth: bool = False
    enabled: bool = True
    notes: str = ""


@dataclass(slots=True)
class SourceQuery:
    """规范化的检索请求（与具体源的查询语法无关）。"""

    term_groups: list[list[str]]
    logic: str
    authors: list[str] = field(default_factory=list)
    venues: list[str] = field(default_factory=list)
    year_from: int | None = None
    year_to: int | None = None
    limit: int = 20
    #: 带字段限定的词项组 `[(field, [term, ...])]`（B3-20）。
    #:
    #: `field` ∈ all / title / abstract / author / venue。**支持字段语法的源**
    #: （arXiv 的 `ti:` / `abs:` / `au:`）用它生成原生查询；不支持的源忽略它、
    #: 退化成书目检索，再由 `services/search/expression.filter_records` 后置过滤兜住
    #: —— 这样「标题含 X」的承诺在每个源上都成立，而不是只在支持的那个源上成立。
    scoped_groups: list[tuple[str, list[str]]] = field(default_factory=list)

    @property
    def flat_terms(self) -> list[str]:
        """扁平化关键词（用于不支持布尔语法的源）。"""
        seen: set[str] = set()
        result: list[str] = []
        for group in self.term_groups:
            for term in group:
                key = term.lower()
                if key not in seen:
                    seen.add(key)
                    result.append(term)
        for _, terms in self.scoped_groups:
            for term in terms:
                key = term.lower()
                if key not in seen:
                    seen.add(key)
                    result.append(term)
        return result


class SourceError(RuntimeError):
    """检索源调用失败。

    kind 取值：auth_required（需授权）、rate_limited（限流）、network（网络/上游异常）、
    invalid_response（响应无法解析）。
    """

    def __init__(self, message: str, kind: str = "network") -> None:
        super().__init__(message)
        self.kind = kind


class SourceAdapter(Protocol):
    """检索源适配器协议。"""

    META: SourceMeta

    def format_query(self, query: SourceQuery) -> str:
        """把规范化查询转换为该源实际发送的查询串（用于检索日志，保证可追溯）。"""
        ...

    def search(self, query: SourceQuery, *, client: httpx.Client | None = None) -> list[SourceRecord]:
        """执行检索并返回归一化记录。"""
        ...


def new_client() -> httpx.Client:
    """创建带统一超时的 HTTP 客户端。"""
    settings = get_settings()
    return httpx.Client(timeout=settings.HTTP_TIMEOUT_SECONDS)


def user_agent() -> str:
    """统一 UA，并在配置了邮箱时进入 Crossref polite pool。"""
    settings = get_settings()
    mailto = settings.CROSSREF_MAILTO or "n/a"
    return f"SCIA-ResearchAgent/0.1 (mailto:{mailto})"


def ensure_response(response: httpx.Response, *, source_label: str) -> None:
    """把非 2xx 响应转换为带 kind 的业务异常。"""
    if response.status_code == 429:
        raise SourceError(f"{source_label} 触发限流（HTTP 429），请稍后重试", kind="rate_limited")
    if response.status_code in (401, 403):
        raise SourceError(f"{source_label} 拒绝访问（HTTP {response.status_code}），可能需要授权", kind="auth_required")
    if response.status_code >= 400:
        raise SourceError(f"{source_label} 返回错误状态 {response.status_code}", kind="network")
