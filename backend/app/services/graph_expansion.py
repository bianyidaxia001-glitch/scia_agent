"""图谱驱动的查询扩展（知识库 × 知识图谱融合的第一层）。

## 为什么要单独一个模块

现有跨语言扩展（`query_expansion.expand_query`）只认**词表**：查询里出现词表里的
中文术语才扩展。词表是人工维护的 190 条，覆盖不全；图谱里有 188 个实体 + 433 条关系，
是**从文献里抽出来的**，能补上词表没有的说法，也能给出**关系上相邻**的概念
（例如「残余应力」在关系里连着「孔隙」「扫描速度」）。

这一层只做一件事：**查询 → 相关实体 → 英文检索词**，不碰打分、不碰排序。

## 边界（改这里之前先看）

1. **只读**：不写库、不改实体、不触发重建。
2. **确定性**：不调用大模型，同一查询永远得到同一批扩展词。可复跑是对比数字的前提。
3. **有上限**：最多 `MAX_GRAPH_TERMS` 个词，且**排在词表扩展词之后**——词表是人工校准的，
   优先级必须高于自动抽取的实体。
4. **不猜**：实体名在查询里必须**字面出现**才算命中（最长优先，避免「孔隙」抢占「孔隙率」）。
   不做模糊匹配，宁可少扩展也不引入噪音。

## 实测口径

`backend/scripts/eval_retrieval.py` 的 20 条固定查询就是它的考场。改动后必须重跑：
Hit@8 / MRR / 溯源率三项都要跟基线比，不能只看「感觉变好了」。
"""

from __future__ import annotations

import logging

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.domain import GraphEntity, GraphRelation
from app.services.query_expansion import bilingual_index

logger = logging.getLogger(__name__)

#: 单次扩展最多追加的英文词数。与词表扩展共享 `MAX_ADDED_TERMS` 的总预算，
#: 这里单独设一个小上限，避免图谱把词表挤出去。
MAX_GRAPH_TERMS = 4

#: 每个命中实体最多取几个邻居。取多了会把无关概念带进来（关系是自动抽的，有噪音）。
MAX_NEIGHBORS_PER_ENTITY = 2


def _match_entities(query: str, entities: list[GraphEntity]) -> list[GraphEntity]:
    """在查询里按「最长优先」找实体，已占用的字符不再参与后续匹配。

    与 `query_expansion._lookup` 同一套策略：不做这层处理，「孔隙」会命中「孔隙率」的
    前半截，导致两个实体同时命中、扩展词翻倍。
    """
    text = (query or "").lower()
    if not text:
        return []

    consumed = [False] * len(text)
    matched: list[GraphEntity] = []
    for entity in sorted(entities, key=lambda e: len(e.display_name or ""), reverse=True):
        name = (entity.display_name or "").strip().lower()
        if len(name) < 2:
            continue
        start = text.find(name)
        if start < 0:
            continue
        if any(consumed[start : start + len(name)]):
            continue
        for pos in range(start, start + len(name)):
            consumed[pos] = True
        matched.append(entity)
    return matched


def _neighbors(db: Session, entity_ids: list, limit_per_entity: int) -> list[GraphEntity]:
    """取命中实体的直接邻居，按置信度与支持数降序。

    `confidence` 是抽取置信度、`support_count` 是被多少条证据支撑；两项都低的
    关系多半是抽取噪音，所以排序后取前几个即可，不做阈值过滤（阈值会在语料变化时失准）。
    """
    if not entity_ids:
        return []

    rows = db.execute(
        select(GraphRelation.subject_id, GraphRelation.object_id)
        .where(
            or_(
                GraphRelation.subject_id.in_(entity_ids),
                GraphRelation.object_id.in_(entity_ids),
            )
        )
        .order_by(GraphRelation.confidence.desc(), GraphRelation.support_count.desc())
        .limit(limit_per_entity * len(entity_ids) * 4)
    ).all()

    seen: set = set(entity_ids)
    picked: list = []
    per_entity: dict = {}
    for subject_id, object_id in rows:
        for own, other in ((subject_id, object_id), (object_id, subject_id)):
            if own not in entity_ids:
                continue
            if other in seen:
                continue
            used = per_entity.get(own, 0)
            if used >= limit_per_entity:
                continue
            per_entity[own] = used + 1
            seen.add(other)
            picked.append(other)

    if not picked:
        return []
    return list(
        db.execute(select(GraphEntity).where(GraphEntity.id.in_(picked))).scalars()
    )


def _english_terms(name: str, index: dict[str, tuple[str, ...]]) -> list[str]:
    """实体名 → 英文检索词。

    两种来源：① 名字本身就是英文（AlSi10Mg / WC）直接可用；
    ② 中文名查双语词典（残余应力 → residual stress）。
    都没有就跳过——**不要**把中文原样塞进检索词，语料是英文的，塞了只会拉低精度。
    """
    if not name:
        return []
    if name.isascii():
        return [name]

    mapped = index.get(name)
    return list(mapped) if mapped else []


def expand_from_graph(db: Session, query: str, *, limit: int = MAX_GRAPH_TERMS) -> list[str]:
    """查询 → 图谱相关实体的英文检索词（去重、保序、有上限）。

    顺序是「先命中实体、后邻居」：命中实体与查询的直接相关度高于邻居。
    """
    try:
        entities = list(db.execute(select(GraphEntity)).scalars())
    except Exception as exc:  # noqa: BLE001 - 图谱读不出来不能拖垮检索
        logger.warning("图谱读取失败，跳过图谱扩展：%s", exc)
        return []
    if not entities:
        return []

    matched = _match_entities(query, entities)
    if not matched:
        return []

    index = bilingual_index()
    terms: list[str] = []
    for entity in matched:
        terms.extend(_english_terms(entity.canonical_name, index))

    for neighbor in _neighbors(db, [e.id for e in matched], MAX_NEIGHBORS_PER_ENTITY):
        terms.extend(_english_terms(neighbor.canonical_name, index))

    deduped: list[str] = []
    seen: set[str] = set()
    for term in terms:
        key = term.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(term.strip())
        if len(deduped) >= limit:
            break
    return deduped
