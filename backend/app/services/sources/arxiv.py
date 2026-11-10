"""arXiv 检索适配器（FR1.2）。

官方接口：https://export.arxiv.org/api/query （Atom XML）
支持字段限定与布尔语法（all: / au: / AND / OR）以及 submittedDate 范围。
"""

import logging
import re
import xml.etree.ElementTree as ET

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
    name="arxiv",
    label="arXiv",
    capabilities=SourceCapabilities(
        keywords=True, booleans=True, authors=True, venues=False, year_range=True
    ),
    notes=(
        "开放接口；不支持刊名过滤（该条件不会生效，已在日志中标注）；"
        "官方语法对括号分组支持有限，同义词按 (A OR B) 展开，建议对召回结果人工抽检"
    ),
)

API_URL = "https://export.arxiv.org/api/query"
_ATOM = "{http://www.w3.org/2005/Atom}"
_ARXIV = "{http://arxiv.org/schemas/atom}"
_ABS_ID_RE = re.compile(r"/abs/([^v]+)(?:v\d+)?$")


def _group_expression(group: list[str]) -> str:
    """词组内部为 OR 关系；多词时必须加括号，避免 AND/OR 优先级歧义。"""
    terms = [f'all:"{term}"' for term in group if term]
    if not terms:
        return ""
    if len(terms) == 1:
        return terms[0]
    return "(" + " OR ".join(terms) + ")"


def format_query(query: SourceQuery) -> str:
    """构造 arXiv 的 search_query 表达式。"""
    joiner = " AND " if query.logic.upper() == "AND" else " OR "
    expressions = [_group_expression(group) for group in query.term_groups if group]
    parts = [f"({joiner.join(expressions)})"] if expressions else []
    if query.authors:
        parts.append("(" + " OR ".join(f'au:"{a}"' for a in query.authors) + ")")
    if query.year_from or query.year_to:
        start = f"{query.year_from or 1990}01010000"
        end = f"{query.year_to or 2100}12312359"
        parts.append(f"submittedDate:[{start} TO {end}]")
    return " AND ".join(parts)


def _build_params(query: SourceQuery) -> dict[str, str]:
    return {
        "search_query": format_query(query),
        "start": "0",
        "max_results": str(query.limit),
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    }


def search(query: SourceQuery, *, client: httpx.Client | None = None) -> list[SourceRecord]:
    """调用 arXiv Atom 接口。"""
    http, owns = (client, False) if client is not None else (new_client(), True)
    try:
        response = http.get(
            API_URL, params=_build_params(query), headers={"User-Agent": user_agent()}
        )
    except httpx.HTTPError as exc:
        raise SourceError(f"arXiv 请求失败：{exc}") from exc
    finally:
        if owns:
            http.close()

    ensure_response(response, source_label="arXiv")
    try:
        root = ET.fromstring(response.text)
    except ET.ParseError as exc:
        raise SourceError("arXiv 响应无法解析（XML 格式异常）", kind="invalid_response") from exc

    records: list[SourceRecord] = []
    for entry in root.findall(f"{_ATOM}entry"):
        record = _to_record(entry)
        if record is not None:
            records.append(record)
    return records


def _to_record(entry: ET.Element) -> SourceRecord | None:
    title = " ".join((entry.findtext(f"{_ATOM}title") or "").split())
    if not title:
        return None

    raw_id = (entry.findtext(f"{_ATOM}id") or "").strip()
    match = _ABS_ID_RE.search(raw_id)
    external_id = match.group(1) if match else raw_id
    if not external_id:
        return None

    authors = [
        " ".join((author.findtext(f"{_ATOM}name") or "").split())
        for author in entry.findall(f"{_ATOM}author")
    ]
    published = entry.findtext(f"{_ATOM}published") or ""
    year = int(published[:4]) if published[:4].isdigit() else None

    summary = " ".join((entry.findtext(f"{_ATOM}summary") or "").split()) or None
    journal_ref = (entry.findtext(f"{_ARXIV}journal_ref") or "").strip()
    doi = normalize_doi(entry.findtext(f"{_ARXIV}doi"))

    return SourceRecord(
        external_id=external_id[:255],
        title=title[:512],
        authors=[name for name in authors if name],
        year=year,
        venue=journal_ref or "arXiv",
        doi=doi,
        abstract=summary,
        url=raw_id or f"https://arxiv.org/abs/{external_id}",
    )
