"""Crossref 检索适配器（FR1.2）。

官方接口：https://api.crossref.org/works
支持：关键词（query.bibliographic）、作者（query.author）、刊名（query.container-title）、
年份范围（filter=from-pub-date/until-pub-date）。
"""

import logging
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from app.core.config import get_settings
from app.services.metadata.crossref import clean_abstract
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
    name="crossref",
    label="Crossref",
    capabilities=SourceCapabilities(
        keywords=True, booleans=False, authors=True, venues=True, year_range=True
    ),
    notes="开放接口，无需授权；建议配置联系邮箱进入 polite pool",
)

_SELECT = "DOI,title,author,issued,container-title,abstract,URL,type"


def format_query(query: SourceQuery) -> str:
    """Crossref 不支持布尔语法，按空格拼关键词（与作者/刊名条件并列）。"""
    parts = [" ".join(query.flat_terms)]
    if query.authors:
        parts.append("authors=" + ",".join(query.authors))
    if query.venues:
        parts.append("venues=" + ",".join(query.venues))
    if query.year_from or query.year_to:
        parts.append(f"years={query.year_from or ''}-{query.year_to or ''}")
    return " | ".join(part for part in parts if part)


def _build_params(query: SourceQuery) -> dict[str, Any]:
    settings = get_settings()
    params: dict[str, Any] = {
        "rows": query.limit,
        "select": _SELECT,
        "query.bibliographic": " ".join(query.flat_terms),
    }
    if settings.CROSSREF_MAILTO:
        params["mailto"] = settings.CROSSREF_MAILTO
    if query.authors:
        params["query.author"] = " ".join(query.authors)
    if query.venues:
        params["query.container-title"] = " ".join(query.venues)

    filters: list[str] = []
    if query.year_from:
        filters.append(f"from-pub-date:{query.year_from}-01-01")
    if query.year_to:
        filters.append(f"until-pub-date:{query.year_to}-12-31")
    if filters:
        params["filter"] = ",".join(filters)
    return params


def search(query: SourceQuery, *, client: httpx.Client | None = None) -> list[SourceRecord]:
    """调用 /works 执行检索。"""
    settings = get_settings()
    url = f"{settings.CROSSREF_API_URL.rstrip('/')}/works"
    http, owns = (client, False) if client is not None else (new_client(), True)
    try:
        response = http.get(
            url,
            params=_build_params(query),
            headers={"User-Agent": user_agent(), "Accept": "application/json"},
        )
    except httpx.HTTPError as exc:
        raise SourceError(f"Crossref 请求失败：{exc}") from exc
    finally:
        if owns:
            http.close()

    ensure_response(response, source_label="Crossref")
    try:
        items = response.json()["message"]["items"]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceError("Crossref 响应无法解析", kind="invalid_response") from exc

    records: list[SourceRecord] = []
    for item in items:
        record = _to_record(item)
        if record is not None:
            records.append(record)
    return records


# 出版年份的合理区间。用于过滤 DOI 里误匹配到的、看起来像年份的数字（如卷号 2024 之前的序号）。
_MIN_YEAR = 1900
_MAX_YEAR_OFFSET = 2  # 允许比当前年份大 2 年：预出版 / online-first 记录


def _coerce_year(raw: Any) -> int | None:
    """把一个可疑值转成合理的出版年份，不合理则返回 None。

    Crossref 里 ``date-parts`` 的元素可能是 ``None``、空字典或字符串，
    直接 ``int()`` 会抛 TypeError/ValueError；历史实现用 try/except 兜底，
    结果是把整条记录的年份静默丢弃（实测某批次 150 条命中全部丢失）。
    这里做显式校验，不做静默兜底。
    """
    if raw is None or isinstance(raw, bool):
        return None
    try:
        year = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    current = datetime.now(UTC).year
    if _MIN_YEAR <= year <= current + _MAX_YEAR_OFFSET:
        return year
    return None


def _extract_year(item: dict[str, Any], *, doi: str | None) -> int | None:
    """按可信度依次尝试多种来源取出版年份。

    顺序：结构化日期字段 → DOI 中的年份片段 → URL 中的四位数年份。
    只在结构化字段全部失效时才回退，避免用 DOI 片段覆盖真实日期。
    """
    # 1) 结构化日期：优先 print/online（正式出版），issued 次之，created 是入库时间最不可信
    for key in ("published-print", "published-online", "issued", "created"):
        date_parts = (item.get(key) or {}).get("date-parts") or []
        for parts in date_parts:
            if not parts:
                continue
            year = _coerce_year(parts[0])
            if year:
                return year

    # 2) DOI 片段，形如 10.1016/j.addma.2023.103500 / 10.1089/3dp.2022.0207
    if doi:
        for token in reversed(doi.split(".")):
            if len(token) >= 4 and token[:4].isdigit():
                year = _coerce_year(token[:4])
                if year:
                    return year

    # 3) URL 中的四位数年份
    url = str(item.get("URL") or "")
    if url:
        for token in re.findall(r"(?<!\d)(\d{4})(?!\d)", url):
            year = _coerce_year(token)
            if year:
                return year

    return None


def _to_record(item: dict[str, Any]) -> SourceRecord | None:
    titles = item.get("title") or []
    title = (titles[0] if titles else "").strip()
    doi = normalize_doi(item.get("DOI"))
    if not title:
        # 无标题的记录无法用于简报，直接丢弃（在日志中体现为结果数差异）
        return None

    authors: list[str] = []
    for author in item.get("author") or []:
        if author.get("name"):
            authors.append(str(author["name"]))
            continue
        full_name = f"{author.get('given') or ''} {author.get('family') or ''}".strip()
        if full_name:
            authors.append(full_name)

    year = _extract_year(item, doi=doi)

    containers = item.get("container-title") or []

    return SourceRecord(
        external_id=doi or str(item.get("URL") or title)[:255],
        title=title[:512],
        authors=authors,
        year=year,
        venue=(containers[0] if containers else None),
        doi=doi,
        abstract=clean_abstract(item.get("abstract")),
        url=str(item.get("URL") or (f"https://doi.org/{doi}" if doi else "")) or None,
    )
