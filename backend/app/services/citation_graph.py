"""引文滚雪球（A-2）。

## 它解决什么问题

研究生调研的真实动作是"从一篇好文献滚出一片"：先读种子，再看它引了谁、谁引了它。
本模块把这个动作自动化，但**只产出候选**，不自动入库——候选里混着大量不相关条目，
让人勾选比让人事后清理更省事。

## 三条设计约束

1. **只产出候选**：不写 documents 表，避免"点了滚雪球，文献库被灌满"。
2. **失败如实记录**：某个源不支持、被限流、某篇种子没有 DOI，都进 `failed` 列表并带原因，
   不静默跳过——否则用户会以为"这篇文献确实没有参考文献"。
3. **深度封顶 2**：引文网络是稠密图，深度 3 会指数膨胀；2 层已能覆盖"种子 → 其参考文献 →
   参考文献的参考文献"，再多的人工筛选成本高于收益。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.user import User
from app.services import library
from app.services.metadata.dedup import build_dedup_key, normalize_doi
from app.services.sources import citations
from app.services.sources.base import SourceError, SourceRecord

logger = logging.getLogger(__name__)

MAX_DEPTH = 2
# 单次扩展的候选总数上限：滚雪球很容易失控，这里做硬护栏
MAX_CANDIDATES = 200


def expand_citations(
    db: Session,
    *,
    actor: User,
    seeds: list[Document],
    direction: str = citations.DIRECTION_REFERENCES,
    depth: int = 1,
    per_seed: int = 20,
    sources: tuple[str, ...] = ("crossref", "semantic_scholar"),
) -> dict[str, Any]:
    """从种子文献出发，按引文关系扩展出候选文献。

    返回结构：
    - `candidates`：去重后的候选，按被引次数（多少个种子指向它）降序
    - `seeds`：实际参与扩展的种子数
    - `queries`：实际发起的源请求数
    - `failed`：失败明细 `[{seed_title, source, reason, kind}]`
    - `truncated`：是否因达到上限而截断
    """
    depth = max(1, min(int(depth), MAX_DEPTH))
    if not seeds:
        return {
            "candidates": [],
            "seeds": 0,
            "queries": 0,
            "failed": [],
            "truncated": False,
            "direction": direction,
            "depth": depth,
        }

    # 库内已有的文献不重复推荐，但仍标 in_library=True，让用户知道"这篇你已经有了"
    existing = {
        build_dedup_key(doi=normalize_doi(d.doi), title=d.title, year=d.year)
        for d in db.scalars(
            select(Document).where(library.visible_condition(actor))
        ).all()
    }

    collected: dict[str, dict[str, Any]] = {}
    failed: list[dict[str, Any]] = []
    queries = 0
    truncated = False

    # 逐层扩展：第 1 层的种子是用户选的文献，第 2 层是第 1 层新发现的候选
    current_layer: list[tuple[str, str | None]] = [
        (d.title or "", d.doi) for d in seeds
    ]

    for level in range(1, depth + 1):
        next_layer: list[tuple[str, str | None]] = []
        for seed_title, seed_doi in current_layer:
            if not seed_doi:
                failed.append(
                    {
                        "seed_title": seed_title,
                        "source": "-",
                        "reason": "该文献没有 DOI，无法查询引文网络",
                        "kind": "no_doi",
                    }
                )
                continue
            for source in sources:
                if not citations.supports(source, direction):
                    failed.append(
                        {
                            "seed_title": seed_title,
                            "source": source,
                            "reason": f"{source} 不提供该方向的引文数据",
                            "kind": "unsupported",
                        }
                    )
                    continue
                queries += 1
                try:
                    records = citations.fetch_references(
                        seed_doi, source=source, limit=per_seed
                    ) if direction == citations.DIRECTION_REFERENCES else citations.fetch_citations(
                        seed_doi, source=source, limit=per_seed
                    )
                except SourceError as exc:
                    failed.append(
                        {
                            "seed_title": seed_title,
                            "source": source,
                            "reason": str(exc),
                            "kind": exc.kind,
                        }
                    )
                    continue
                except Exception as exc:
                    logger.warning("引文扩展异常 seed=%s source=%s", seed_doi, source, exc_info=True)
                    failed.append(
                        {
                            "seed_title": seed_title,
                            "source": source,
                            "reason": f"未预期的错误：{exc}",
                            "kind": "unexpected",
                        }
                    )
                    continue

                for record in records:
                    key = _merge_key(record)
                    entry = collected.get(key)
                    if entry is None:
                        if len(collected) >= MAX_CANDIDATES:
                            truncated = True
                            break
                        entry = _to_candidate(record, key, source)
                        entry["in_library"] = key in existing
                        collected[key] = entry
                    # 同一候选可能被多个种子/多个源指向，计数越高说明它越"绕不开"
                    if seed_title not in entry["seed_titles"]:
                        entry["seed_titles"].append(seed_title)
                    if source not in entry["sources"]:
                        entry["sources"].append(source)
                    if record.abstract and not entry.get("abstract"):
                        entry["abstract"] = record.abstract
                    next_layer.append((record.title, record.doi))
                if truncated:
                    break
            if truncated:
                break
        if truncated or level >= depth:
            break
        # 下一层只取本轮新发现的、带 DOI 的条目，且数量收敛，防止指数膨胀
        current_layer = _dedupe_layer(next_layer)[:10]

    candidates = sorted(
        collected.values(), key=lambda c: (-len(c["seed_titles"]), c["title"])
    )
    return {
        "candidates": candidates,
        "seeds": len(seeds),
        "queries": queries,
        "failed": failed,
        "truncated": truncated,
        "direction": direction,
        "depth": depth,
    }


def _merge_key(record: SourceRecord) -> str:
    """候选去重键：有 DOI 用 DOI，否则用标题+年份。"""
    doi = normalize_doi(record.doi)
    if doi:
        return f"doi:{doi}"
    return build_dedup_key(doi=None, title=record.title, year=record.year)


def _to_candidate(record: SourceRecord, key: str, source: str) -> dict[str, Any]:
    """候选的初始形态。

    `source` / `external_id` 是**导入时要回传的指针**（B3-12）：
    前端拿不到、也不该拿到「可信的元数据」，它只需要记住「去哪个源的哪一条取」。
    取第一条提供它的记录即可 —— 同一条候选可能被 Crossref 与 S2 同时给出，
    任选其一都能取到同一条元数据，没必要在界面上暴露「用哪个源去取」。
    """
    return {
        "key": key,
        "title": record.title,
        "authors": list(record.authors),
        "year": record.year,
        "venue": record.venue,
        "doi": record.doi,
        "url": record.url,
        "abstract": record.abstract,
        "sources": [],
        "seed_titles": [],
        "in_library": False,
        "source": source,
        "external_id": record.external_id,
    }


def _dedupe_layer(layer: list[tuple[str, str | None]]) -> list[tuple[str, str | None]]:
    seen: set[str] = set()
    result: list[tuple[str, str | None]] = []
    for title, doi in layer:
        key = normalize_doi(doi) or (title or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append((title, doi))
    return result
