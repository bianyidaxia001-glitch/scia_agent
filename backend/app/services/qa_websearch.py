"""联网检索补充（知识库/附件无据时兜底）。

合规边界（与 FR1.3 一致）：
- **只调用各平台官方开放接口**（arXiv / Crossref / Semantic Scholar），不做任何页面抓取；
- 需机构授权的源（Web of Science / Scopus / CNKI / 万方）不在这里实现，调用会明确报错；
- 联网结果的来源、URL、尝试明细（哪几个源、各自返回多少条、为什么失败）全部如实上报，
  不把「联网失败」伪装成「没有相关资料」。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import httpx

from app.core.config import get_settings
from app.services.rag import tokenize
from app.services.sources import SourceError, SourceQuery, get_adapter

logger = logging.getLogger(__name__)

MAX_QUERY_TERMS = 8


@dataclass(slots=True)
class WebHit:
    """联网检索命中的文献记录（摘要即为可引用的证据片段）。"""

    source: str
    source_label: str
    title: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    url: str | None = None
    doi: str | None = None
    abstract: str | None = None

    @property
    def evidence_text(self) -> str:
        """作为上下文片段使用的正文（摘要），无摘要时退化为标题。"""
        return (self.abstract or "").strip() or self.title


def configured_sources() -> list[str]:
    """已配置的联网检索源（默认 arxiv / crossref / semantic_scholar）。"""
    raw = get_settings().QA_WEB_SOURCES or ""
    return [item.strip() for item in raw.split(",") if item.strip()]


def latin_terms(query: str) -> list[str]:
    """从查询中提取拉丁词项（英文/数字），用于外文官方接口检索。"""
    seen: set[str] = set()
    result: list[str] = []
    for term in tokenize(query):
        if len(term) < 3 or not term.isascii():
            continue
        if term in seen:
            continue
        seen.add(term)
        result.append(term)
    return result


def web_search(
    query: str,
    *,
    sources: list[str] | None = None,
    per_source: int | None = None,
    limit: int | None = None,
    client: httpx.Client | None = None,
) -> tuple[list[WebHit], list[dict]]:
    """按查询串联网检索，返回 (去重后的命中, 逐源尝试明细)。

    单个源失败不影响其它源；全部失败时返回空命中并保留失败原因（调用方据此如实说明）。
    """
    settings = get_settings()
    targets = sources if sources else configured_sources()
    per_source = per_source or settings.QA_WEB_RESULTS_PER_SOURCE
    limit = limit or settings.QA_WEB_MAX_RESULTS

    terms = latin_terms(query) or ([query.strip()] if query.strip() else [])
    if not terms:
        return [], [{"source": "-", "status": "skipped", "reason": "查询为空，未发起联网检索"}]

    source_query = SourceQuery(term_groups=[terms[:MAX_QUERY_TERMS]], logic="OR", limit=per_source)

    http, owns = (
        (client, False)
        if client is not None
        else (httpx.Client(timeout=settings.QA_WEB_TIMEOUT_SECONDS), True)
    )
    hits: list[WebHit] = []
    attempts: list[dict] = []
    try:
        for name in targets:
            try:
                adapter = get_adapter(name)
                records = adapter.search(source_query, client=http)
            except SourceError as exc:
                attempts.append({"source": name, "status": "failed", "reason": f"[{exc.kind}] {exc}"})
                logger.warning("联网检索源失败 source=%s error=%s", name, exc)
                continue
            except Exception as exc:
                attempts.append({"source": name, "status": "failed", "reason": f"未预期错误：{exc}"})
                logger.exception("联网检索源出现未预期错误 source=%s", name)
                continue

            label = adapter.META.label
            for record in records:
                hits.append(
                    WebHit(
                        source=name,
                        source_label=label,
                        title=record.title,
                        authors=list(record.authors or []),
                        year=record.year,
                        venue=record.venue,
                        url=record.url,
                        doi=record.doi,
                        abstract=record.abstract,
                    )
                )
            attempts.append({"source": name, "status": "ok", "result_count": len(records)})
    finally:
        if owns:
            http.close()

    return _rank(_dedupe(hits), terms)[:limit], attempts


def _dedupe(hits: list[WebHit]) -> list[WebHit]:
    """跨源去重（标题归一化后相同视为同一篇），保留摘要更完整、年份更新的一条；保持输入顺序。"""
    best: dict[str, WebHit] = {}
    for hit in hits:
        key = "".join(str(hit.title or "").lower().split())[:120]
        if not key:
            continue
        current = best.get(key)
        if current is None or _quality(hit) > _quality(current):
            best[key] = hit
    return list(best.values())


def _match_count(hit: WebHit, terms: list[str]) -> int:
    """命中查询词项的个数（标题 + 摘要）。"""
    text = f"{hit.title or ''} {hit.abstract or ''}".lower()
    return sum(1 for term in terms if term in text)


def _rank(hits: list[WebHit], terms: list[str]) -> list[WebHit]:
    """按相关性重排并过滤噪声。

    官方接口多为「任一关键词命中」的宽召回（arXiv 还按投稿时间倒序），直接喂给模型会掺入大量
    无关结果（例如 ML 论文里的 "ablation study" 会命中 ablation）。这里做一道可解释的过滤：
    多词查询要求命中 ≥2 个词项；若过滤后为空则放宽到 ≥1；仍为空则如实保留原结果（由模型自行判断）。
    """
    if not hits or not terms:
        return hits

    ranked = sorted(
        hits,
        key=lambda hit: (_match_count(hit, terms), 1 if (hit.abstract or "").strip() else 0, hit.year or 0),
        reverse=True,
    )
    strict = min(2, len(terms))
    filtered = [hit for hit in ranked if _match_count(hit, terms) >= strict]
    if not filtered:
        filtered = [hit for hit in ranked if _match_count(hit, terms) >= 1]
    logger.info(
        "联网检索相关性过滤：输入 %s 条 → 保留 %s 条（词项 %s，阈值 %s）",
        len(hits),
        len(filtered),
        terms,
        strict,
    )
    return filtered or ranked


def _quality(hit: WebHit) -> tuple[int, int]:
    """质量口径：有摘要优先，其次年份更新（跨源去重时用于择优）。"""
    return (1 if (hit.abstract or "").strip() else 0, hit.year or 0)
