"""PubMed（NCBI E-utilities）检索适配器（FR1.2）。

官方接口（无需授权，官方要求控制频率）：
- esearch：https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi  （获取 PMID 列表）
- esummary：https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi （获取元数据）

支持字段限定：Title/Abstract、Author、Journal、Date - Publication。
"""

import logging
from typing import Any

import httpx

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
    name="pubmed",
    label="PubMed",
    capabilities=SourceCapabilities(
        keywords=True, booleans=True, authors=True, venues=True, year_range=True
    ),
    notes="官方 E-utilities 开放接口，无需授权；请控制调用频率",
)

ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"


def _group_expression(group: list[str]) -> str:
    return " OR ".join(f'"{term}"[Title/Abstract]' for term in group if term)


def format_query(query: SourceQuery) -> str:
    """构造 PubMed 的 term 表达式。"""
    joiner = " AND " if query.logic.upper() == "AND" else " OR "
    expressions = [f"({_group_expression(group)})" for group in query.term_groups if group]
    parts = [joiner.join(expressions)] if expressions else []
    if query.authors:
        parts.append("(" + " OR ".join(f'"{a}"[Author]' for a in query.authors) + ")")
    if query.venues:
        parts.append("(" + " OR ".join(f'"{v}"[Journal]' for v in query.venues) + ")")
    if query.year_from or query.year_to:
        start = query.year_from or 1800
        end = query.year_to or 2100
        parts.append(f'("{start}"[Date - Publication] : "{end}"[Date - Publication])')
    return " AND ".join(part for part in parts if part)


def search(query: SourceQuery, *, client: httpx.Client | None = None) -> list[SourceRecord]:
    """先 esearch 取 PMID，再 esummary 取元数据。"""
    http, owns = (client, False) if client is not None else (new_client(), True)
    try:
        ids = _esearch(http, format_query(query), query.limit)
        if not ids:
            return []
        return _esummary(http, ids)
    except httpx.HTTPError as exc:
        raise SourceError(f"PubMed 请求失败：{exc}") from exc
    finally:
        if owns:
            http.close()


def _esearch(client: httpx.Client, term: str, limit: int) -> list[str]:
    response = client.get(
        ESEARCH_URL,
        params={
            "db": "pubmed",
            "term": term,
            "retmax": str(limit),
            "retmode": "json",
            "sort": "date",
        },
        headers={"User-Agent": user_agent()},
    )
    ensure_response(response, source_label="PubMed")
    try:
        result = response.json()["esearchresult"]
        return [str(item) for item in (result.get("idlist") or [])]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceError("PubMed esearch 响应无法解析", kind="invalid_response") from exc


def _esummary(client: httpx.Client, ids: list[str]) -> list[SourceRecord]:
    response = client.get(
        ESUMMARY_URL,
        params={"db": "pubmed", "id": ",".join(ids), "retmode": "json"},
        headers={"User-Agent": user_agent()},
    )
    ensure_response(response, source_label="PubMed")
    try:
        payload = response.json()["result"]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceError("PubMed esummary 响应无法解析", kind="invalid_response") from exc

    records: list[SourceRecord] = []
    for uid in payload.get("uids") or []:
        item = payload.get(str(uid))
        if isinstance(item, dict):
            record = _to_record(str(uid), item)
            if record is not None:
                records.append(record)
    return records


def _to_record(uid: str, item: dict[str, Any]) -> SourceRecord | None:
    title = " ".join(str(item.get("title") or "").split()).rstrip(".")
    if not title:
        return None

    authors = [
        str(author["name"]) for author in (item.get("authors") or []) if author.get("name")
    ]

    year: int | None = None
    pubdate = str(item.get("pubdate") or "")
    if pubdate[:4].isdigit():
        year = int(pubdate[:4])

    doi = None
    url = f"https://pubmed.ncbi.nlm.nih.gov/{uid}/"
    for article_id in item.get("articleids") or []:
        if str(article_id.get("idtype")) == "doi":
            doi = normalize_doi(article_id.get("value"))
            if doi:
                url = f"https://doi.org/{doi}"
            break

    venue = str(item.get("fulljournalname") or item.get("source") or "") or None

    return SourceRecord(
        external_id=uid,
        title=title[:512],
        authors=authors,
        year=year,
        venue=venue,
        doi=doi,
        abstract=None,  # esummary 不返回摘要；需要摘要时走 efetch（后续迭代）
        url=url,
    )
