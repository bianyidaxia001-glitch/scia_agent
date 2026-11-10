"""Semantic Scholar 检索适配器（FR1.2）。

官方接口：https://api.semanticscholar.org/graph/v1/paper/search
免费额度有限；若配置了 API Key 会随请求发送以提升额度。
"""

import logging
from typing import Any

import httpx

from app.core.config import get_settings
from app.services.metadata.dedup import normalize_doi
from app.services.sources.base import (
    SourceCapabilities,
    SourceError,
    SourceMeta,
    SourceQuery,
    SourceRecord,
    ensure_response,
    new_client,
    user_agent,
)

logger = logging.getLogger(__name__)

META = SourceMeta(
    name="semantic_scholar",
    label="Semantic Scholar",
    capabilities=SourceCapabilities(
        keywords=True, booleans=False, authors=False, venues=False, year_range=True
    ),
    notes="开放接口；免费额度有限，可配置 API Key 提升限额",
)

SEARCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
_FIELDS = "paperId,title,abstract,year,venue,externalIds,url,authors"


def format_query(query: SourceQuery) -> str:
    """该接口只接受自由文本查询，布尔条件不生效（如实记录在 applied_filters 中）。"""
    parts = [" ".join(query.flat_terms)]
    if query.year_from or query.year_to:
        parts.append(f"years={query.year_from or ''}-{query.year_to or ''}")
    return " | ".join(part for part in parts if part)


def _build_params(query: SourceQuery) -> dict[str, Any]:
    params: dict[str, Any] = {
        "query": " ".join(query.flat_terms),
        "limit": min(query.limit, 100),
        "fields": _FIELDS,
    }
    if query.year_from or query.year_to:
        params["year"] = f"{query.year_from or ''}-{query.year_to or ''}"
    return params


def search(query: SourceQuery, *, client: httpx.Client | None = None) -> list[SourceRecord]:
    """调用图接口的论文检索端点。"""
    settings = get_settings()
    headers = {"User-Agent": user_agent(), "Accept": "application/json"}
    if settings.SEMANTIC_SCHOLAR_API_KEY:
        headers["x-api-key"] = settings.SEMANTIC_SCHOLAR_API_KEY

    http, owns = (client, False) if client is not None else (new_client(), True)
    try:
        response = http.get(SEARCH_URL, params=_build_params(query), headers=headers)
    except httpx.HTTPError as exc:
        raise SourceError(f"Semantic Scholar 请求失败：{exc}") from exc
    finally:
        if owns:
            http.close()

    ensure_response(response, source_label="Semantic Scholar")
    try:
        payload = response.json()
        data = payload.get("data") or []
    except (ValueError, AttributeError, TypeError) as exc:
        raise SourceError("Semantic Scholar 响应无法解析", kind="invalid_response") from exc

    records: list[SourceRecord] = []
    for item in data:
        record = _to_record(item)
        if record is not None:
            records.append(record)
    return records


def _to_record(item: dict[str, Any]) -> SourceRecord | None:
    title = str(item.get("title") or "").strip()
    paper_id = item.get("paperId")
    if not title or not paper_id:
        return None

    external_ids = item.get("externalIds") or {}
    doi = normalize_doi(external_ids.get("DOI"))
    authors = [str(author["name"]) for author in (item.get("authors") or []) if author.get("name")]

    return SourceRecord(
        external_id=str(paper_id),
        title=title[:512],
        authors=authors,
        year=item.get("year"),
        venue=(item.get("venue") or None),
        doi=doi,
        abstract=(str(item["abstract"]).strip() or None) if item.get("abstract") else None,
        url=item.get("url") or (f"https://doi.org/{doi}" if doi else None),
    )
