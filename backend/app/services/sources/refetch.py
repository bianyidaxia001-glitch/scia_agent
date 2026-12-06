"""按 `(source, external_id)` 重新抓一条元数据（B3-12）。

## 为什么需要「重新抓」而不是让前端把元数据传回来

引文扩展的候选来自 Crossref / Semantic Scholar 的公开接口，前端拿到后渲染成表格。
如果导入时让前端把那一行元数据回传，就等于**信任浏览器里的任意 JSON**：

- 改一个 `doi` 就能把 A 论文写成 B 论文的 DOI，而 `dedup_key` 会按它去重，
  之后真导入 B 时被判成「重复」直接跳过 —— 数据脏了且不可察觉；
- 标题、作者、年份都能随便填，`metadata_confidence` 还能写 1.0，
  界面上一路绿灯。

所以接口只收「去哪里取哪一条」这个**指针**，元数据一律由服务端重新取。
代价是每导入一条要一次网络往返；换来的是「库里每一条都能追溯到源」。

## 支持矩阵

| source | external_id 是什么 | 支持 |
|---|---|---|
| `crossref` | DOI | ✅ 走 Crossref 官方接口 |
| `semantic_scholar` | paperId，或 `DOI:10.…` | ✅ 走 S2 Graph API |
| `arxiv` / `pubmed` | —— | ❌ 引文网络本来就不支持这两个源（见 `sources/citations.py` 的支持矩阵），不会出现在候选里 |

## 为什么不支持「只有标题、没有标识符」的候选

Crossref 的 `reference` 数组里有一部分条目既无 DOI 也只有一句话标题。
那种候选在 `citation_graph` 里仍会展示（用户能看见「它引用了这篇」），
但**导入时无法重新取到元数据** —— 只能报 `unresolvable` 让它单独失败。
这一条不静默跳过：否则用户勾了 5 条只进来 3 条，会以为是自己点漏了。
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.core.config import get_settings
from app.services.metadata.crossref import MetadataFetchError, fetch_doi_metadata
from app.services.metadata.dedup import normalize_doi
from app.services.metadata.types import PaperMetadata

logger = logging.getLogger(__name__)

#: 引文扩展里会出现、且能按 id 重取的源。
SUPPORTED_SOURCES = ("crossref", "semantic_scholar")

_S2_FIELDS = "paperId,title,abstract,year,venue,externalIds,url,authors"


class RefetchError(RuntimeError):
    """重取失败。`kind` 供上层翻译成用户能看懂的原因。"""

    def __init__(self, message: str, *, kind: str = "network") -> None:
        super().__init__(message)
        self.kind = kind


def looks_like_doi(value: str) -> bool:
    """粗判是否 DOI 形态（`10.` 开头且含 `/`）。

    不做严格校验（不查校验位）：这里只用来区分「这个 external_id 是 DOI
    还是论文标题片段」。判错的最坏后果是白跑一次请求、拿到 404，
    用户看到的是「Crossref 未收录该 DOI」——可理解。
    """
    text = value.strip()
    return text.startswith("10.") and "/" in text


def fetch_by_id(
    source: str, external_id: str, *, client: httpx.Client | None = None
) -> tuple[PaperMetadata, str]:
    """按 `(source, external_id)` 取一条元数据。

    返回 `(metadata, 渠道名)`。渠道名写进 `documents.source`，
    让「这批是从哪来的」能被统计 —— 与 `source_type`（录入方式）分开记。
    """
    source = source.strip().lower()
    external_id = external_id.strip()

    if source == "crossref":
        return _from_crossref(external_id, client=client)
    if source == "semantic_scholar":
        return _from_semantic_scholar(external_id, client=client)
    raise RefetchError(
        f"不从 {source} 按 id 重取元数据（引文网络不支持该源）", kind="unsupported"
    )


def _from_crossref(
    external_id: str, *, client: httpx.Client | None
) -> tuple[PaperMetadata, str]:
    """Crossref 的候选里 `external_id` 是 DOI；无 DOI 时退化成标题片段，必然取不到。"""
    if not looks_like_doi(external_id):
        raise RefetchError(
            "这条候选没有 DOI，无法重新取元数据（Crossref 只按 DOI 查询）",
            kind="unresolvable",
        )
    doi = normalize_doi(external_id)
    try:
        metadata = fetch_doi_metadata(doi, client=client)
    except MetadataFetchError as exc:
        # 源的错误分类原样透出（not_found / invalid / network），
        # 上层据此决定「这条失败」还是「整个请求失败」
        raise RefetchError(str(exc), kind=exc.kind) from exc
    if not metadata.title:
        raise RefetchError("Crossref 返回的条目没有标题", kind="invalid_response")
    # 官方结构化接口：置信度高（见 `PaperMetadata.confidence` 的口径说明）
    metadata.confidence = max(metadata.confidence, 0.95)
    return metadata, "crossref"


def _from_semantic_scholar(
    external_id: str, *, client: httpx.Client | None
) -> tuple[PaperMetadata, str]:
    """S2 的 `external_id` 可能是 paperId，也可能是 DOI（见 `sources/citations.py`）。"""
    settings = get_settings()
    # S2 的 id 前缀是它自己的约定：传 DOI 必须写成 `DOI:10.…`，裸 paperId 不加前缀
    paper_id = f"DOI:{normalize_doi(external_id)}" if looks_like_doi(external_id) else external_id
    url = f"https://api.semanticscholar.org/graph/v1/paper/{paper_id}"
    headers: dict[str, str] = {}
    if settings.SEMANTIC_SCHOLAR_API_KEY:
        headers["x-api-key"] = settings.SEMANTIC_SCHOLAR_API_KEY

    owned = client is None
    http = client or httpx.Client(timeout=settings.HTTP_TIMEOUT_SECONDS)
    try:
        try:
            response = http.get(url, params={"fields": _S2_FIELDS}, headers=headers)
        except httpx.HTTPError as exc:
            raise RefetchError(f"Semantic Scholar 请求失败：{exc}", kind="network") from exc
        if response.status_code == 404:
            raise RefetchError("Semantic Scholar 未收录该条目", kind="not_found")
        if response.status_code == 429:
            raise RefetchError(
                "Semantic Scholar 触发限流（HTTP 429），可配置 API Key 提升额度",
                kind="rate_limited",
            )
        if response.status_code != 200:
            raise RefetchError(
                f"Semantic Scholar 返回 {response.status_code}", kind="network"
            )
        try:
            payload: dict[str, Any] = response.json()
        except ValueError as exc:
            raise RefetchError("Semantic Scholar 响应无法解析", kind="invalid_response") from exc
    finally:
        if owned:
            http.close()

    title = str(payload.get("title") or "").strip()
    if not title:
        raise RefetchError("Semantic Scholar 返回的条目没有标题", kind="invalid_response")

    external_ids = payload.get("externalIds") or {}
    doi = normalize_doi(external_ids.get("DOI")) if isinstance(external_ids, dict) else None
    authors = [
        str(author["name"]).strip()
        for author in (payload.get("authors") or [])
        if isinstance(author, dict) and author.get("name")
    ]
    year = payload.get("year")
    return (
        PaperMetadata(
            title=title[:512],
            authors=authors,
            year=year if isinstance(year, int) else None,
            venue=(str(payload.get("venue")).strip() or None) if payload.get("venue") else None,
            doi=doi,
            abstract=(str(payload["abstract"]).strip() or None)
            if payload.get("abstract")
            else None,
            url=payload.get("url") or (f"https://doi.org/{doi}" if doi else None),
            # S2 的元数据来自出版商回传，比 PDF 启发式可靠、但不如 Crossref 权威
            confidence=0.85,
        ),
        "semantic_scholar",
    )


__all__ = ["RefetchError", "SUPPORTED_SOURCES", "fetch_by_id", "looks_like_doi"]
