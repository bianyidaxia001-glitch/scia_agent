"""引文网络抓取（A-2）。

## 能力边界（如实披露，不做假装）

各源对"参考文献 / 被引文献"的支持并不一致：

| 源 | 参考文献（向后） | 被引文献（向前） |
|---|---|---|
| Crossref | 支持（`message.reference`） | 不支持 |
| Semantic Scholar | 支持 | 支持 |
| arXiv | 不支持 | 不支持 |
| PubMed | 不支持 | 不支持 |

不支持时抛 `SourceError(kind="unsupported")`，由上层如实转成"该源不提供此能力"，
而不是返回空列表——空列表会被误读成"这篇文献没有参考文献"。

## 合规

只调官方公开 API（Crossref REST、Semantic Scholar Graph API），不抓页面。
Crossref 的 `reference` 字段本身不保证完整（部分出版商不回传），缺失时按实际条数返回。
"""

from __future__ import annotations

import logging

import httpx

from app.core.config import get_settings
from app.services.sources.base import SourceError, SourceRecord

logger = logging.getLogger(__name__)

# 语义化方向，避免调用方传 "ref"/"cite" 之类易拼错的字符串
DIRECTION_REFERENCES = "references"
DIRECTION_CITATIONS = "citations"

# 各源对两个方向的支持矩阵；上层据此决定是否调用，避免无谓的失败请求
SUPPORTED: dict[str, set[str]] = {
    "crossref": {DIRECTION_REFERENCES},
    "semantic_scholar": {DIRECTION_REFERENCES, DIRECTION_CITATIONS},
    "arxiv": set(),
    "pubmed": set(),
}

# Crossref reference 数组里 author 字段可能是 "Zhang, S." 这类字符串，
# 也常整段缺失；这里只取能可靠解析的部分，其余留空而不是猜。
_MAX_AUTHORS = 20


def supports(source: str, direction: str) -> bool:
    """该源是否支持指定方向。"""
    return direction in SUPPORTED.get(source, set())


def fetch_references(
    identifier: str,
    *,
    source: str,
    limit: int = 20,
    client: httpx.Client | None = None,
) -> list[SourceRecord]:
    """取一篇文献的参考文献（它引用了谁）。"""
    if not supports(source, DIRECTION_REFERENCES):
        raise SourceError(f"{source} 不提供参考文献数据", kind="unsupported")
    if source == "crossref":
        return _crossref_references(identifier, limit=limit, client=client)
    if source == "semantic_scholar":
        return _s2_list(identifier, limit=limit, direction="references", client=client)
    raise SourceError(f"{source} 不提供参考文献数据", kind="unsupported")


def fetch_citations(
    identifier: str,
    *,
    source: str,
    limit: int = 20,
    client: httpx.Client | None = None,
) -> list[SourceRecord]:
    """取一篇文献的被引文献（谁引用了它）。"""
    if not supports(source, DIRECTION_CITATIONS):
        raise SourceError(f"{source} 不提供被引数据", kind="unsupported")
    if source == "semantic_scholar":
        return _s2_list(identifier, limit=limit, direction="citations", client=client)
    raise SourceError(f"{source} 不提供被引数据", kind="unsupported")


# ---------------- Crossref ----------------


def _crossref_references(
    doi: str, *, limit: int, client: httpx.Client | None
) -> list[SourceRecord]:
    settings = get_settings()
    url = f"{settings.CROSSREF_API_URL.rstrip('/')}/works/{doi}"
    headers = {}
    if settings.CROSSREF_MAILTO:
        headers["User-Agent"] = f"SCIA/0.1 (mailto:{settings.CROSSREF_MAILTO})"

    owned = client is None
    http = client or httpx.Client(timeout=settings.HTTP_TIMEOUT_SECONDS)
    try:
        try:
            response = http.get(url, headers=headers)
        except httpx.HTTPError as exc:
            raise SourceError(f"Crossref 引文请求失败：{exc}") from exc
        if response.status_code == 404:
            raise SourceError("Crossref 未收录该 DOI", kind="not_found")
        if response.status_code != 200:
            raise SourceError(
                f"Crossref 返回 {response.status_code}", kind="network"
            )
        try:
            message = response.json().get("message") or {}
        except ValueError as exc:
            raise SourceError("Crossref 引文响应无法解析", kind="invalid_response") from exc
    finally:
        if owned:
            http.close()

    refs = message.get("reference") or []
    records: list[SourceRecord] = []
    seen: set[str] = set()
    for item in refs:
        if not isinstance(item, dict):
            continue
        title = _clean(item.get("article-title") or item.get("unstructured"))
        record_doi = _clean(item.get("DOI"))
        # 无 DOI 且无标题的条目无法去重也无法展示，直接丢弃
        if record_doi is None and title is None:
            continue
        key = record_doi or (title or "").lower()
        if key in seen:
            continue
        seen.add(key)
        records.append(
            SourceRecord(
                external_id=record_doi or key,
                title=title or "（Crossref 未提供标题）",
                authors=_split_authors(item.get("author")),
                year=_as_int(item.get("year")),
                venue=_clean(item.get("journal-title")),
                doi=record_doi,
                abstract=None,
                url=f"https://doi.org/{record_doi}" if record_doi else None,
            )
        )
        if len(records) >= limit:
            break
    return records


# ---------------- Semantic Scholar ----------------

_S2_FIELDS = "title,authors,year,venue,externalIds,abstract,url"


def _s2_list(
    doi: str,
    *,
    limit: int,
    direction: str,
    client: httpx.Client | None,
) -> list[SourceRecord]:
    settings = get_settings()
    base = "https://api.semanticscholar.org/graph/v1/paper"
    url = f"{base}/DOI:{doi}/{direction}"
    params = {"fields": _S2_FIELDS, "limit": min(limit, 100)}
    headers: dict[str, str] = {}
    if settings.SEMANTIC_SCHOLAR_API_KEY:
        headers["x-api-key"] = settings.SEMANTIC_SCHOLAR_API_KEY

    owned = client is None
    http = client or httpx.Client(timeout=settings.HTTP_TIMEOUT_SECONDS)
    try:
        try:
            response = http.get(url, params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise SourceError(f"Semantic Scholar 引文请求失败：{exc}") from exc
        if response.status_code == 429:
            # 无 Key 时共享池常年限流，这是已知限制（risk-register R22）
            raise SourceError(
                "Semantic Scholar 触发限流（HTTP 429），可配置 API Key 提升额度",
                kind="rate_limited",
            )
        if response.status_code != 200:
            raise SourceError(
                f"Semantic Scholar 返回 {response.status_code}", kind="network"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise SourceError(
                "Semantic Scholar 引文响应无法解析", kind="invalid_response"
            ) from exc
    finally:
        if owned:
            http.close()

    # S2 的返回统一包在 data[].citedPaper / data[].citingPaper 里，字段名随方向而变
    wrapper = "citedPaper" if direction == "references" else "citingPaper"
    rows = payload.get("data") or []
    records: list[SourceRecord] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        paper = row.get(wrapper) or {}
        if not isinstance(paper, dict):
            continue
        title = _clean(paper.get("title"))
        if title is None:
            continue
        external = paper.get("externalIds") or {}
        record_doi = _clean(external.get("DOI")) if isinstance(external, dict) else None
        key = record_doi or title.lower()
        if key in seen:
            continue
        seen.add(key)
        records.append(
            SourceRecord(
                external_id=record_doi or str(paper.get("paperId") or key),
                title=title,
                authors=[
                    str(a.get("name"))
                    for a in (paper.get("authors") or [])[:_MAX_AUTHORS]
                    if isinstance(a, dict) and a.get("name")
                ],
                year=_as_int(paper.get("year")),
                venue=_clean(paper.get("venue")),
                doi=record_doi,
                abstract=_clean(paper.get("abstract")),
                url=_clean(paper.get("url"))
                or (f"https://doi.org/{record_doi}" if record_doi else None),
            )
        )
        if len(records) >= limit:
            break
    return records


# ---------------- 小工具 ----------------


def _clean(value: object) -> str | None:
    """去掉首尾空白，空串归一为 None（下游据此判断"字段缺失"而非"空字符串"）。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _as_int(value: object) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _split_authors(value: object) -> list[str]:
    """Crossref 的 reference.author 是字符串（可能多人以分号分隔），不是结构化数组。"""
    if isinstance(value, list):
        names: list[str] = []
        for item in value:
            if isinstance(item, str):
                names.append(item.strip())
            elif isinstance(item, dict):
                family = _clean(item.get("family"))
                given = _clean(item.get("given"))
                if family:
                    names.append(f"{given} {family}".strip() if given else family)
        return names[:_MAX_AUTHORS]
    if isinstance(value, str):
        parts = [p.strip() for p in value.replace(";", ",").split(",")]
        return [p for p in parts if p][:_MAX_AUTHORS]
    return []
