"""图谱的可视化子图（只读，不参与建图）。

## 为什么单独成文件

`graph.py` 已经有 1846 行，承担了建图、合并、锁定、路径推理等多类职责。
子图查询与它们没有共享状态，唯一依赖是 `get_entity` 与两个 ORM 模型，
因此单独拆出：既让建图逻辑的阅读面变小，也让"可视化相关改动"不会碰到建图代码。

依赖方向是单向的（graph_view → graph），不存在循环导入。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.domain import GraphEntity, GraphRelation
from app.services.domain import finance_ontology
from app.services.domain.graph import get_entity

#: 两套本体的实体类型集合。可视化时按本体筛，避免「材料占满 80 个名额、
#: 金融一个都看不到」——实测材料关系数是金融的 4 倍，按度数取主干必然全是材料。
MATERIAL_ENTITY_TYPES: frozenset[str] = frozenset(
    {"material", "process", "parameter", "parameter_value", "defect", "property", "property_value"}
)
FINANCE_ENTITY_TYPES: frozenset[str] = frozenset(
    {
        finance_ontology.ENTITY_POLICY,
        finance_ontology.ENTITY_MARKET,
        finance_ontology.ENTITY_SUBJECT,
        finance_ontology.ENTITY_OUTCOME,
        finance_ontology.ENTITY_MECHANISM,
        finance_ontology.ENTITY_THEORY,
        finance_ontology.ENTITY_METHOD,
    }
)
ONTOLOGY_ENTITY_TYPES: dict[str, frozenset[str]] = {
    "material": MATERIAL_ENTITY_TYPES,
    "finance": FINANCE_ENTITY_TYPES,
}


# ---------------- B7-5 年份索引 ----------------


def _year_by_document(db: Session) -> dict[str, int]:
    """文献 id（去连字符）→ 发表年。只取两列，全表扫描很便宜。

    ## 为什么在 Python 侧匹配而不是 SQL join

    `graph_relations.evidence` 里的 `document_id` 是**带连字符**的 UUID，
    而 `sa.Uuid` 在 SQLite 里存 32 位**无连字符** hex。直接写 SQL join
    会一条都匹配不上，且**不报错、返回空**（实测第一版算出 0/439，差点
    据此判断「没有年份数据」）。

    在 Python 侧统一 `replace("-", "")` 之后匹配，两端格式差异被吃在一处，
    比在 SQL 里嵌 `replace()` 更好读，也不受不同数据库存储格式影响。
    """
    from app.models.document import Document

    rows = db.execute(select(Document.id, Document.year).where(Document.year.is_not(None))).all()
    result: dict[str, int] = {}
    for doc_id, year in rows:
        if year is None:
            continue
        result[str(doc_id).replace("-", "")] = int(year)
    return result


def first_year_by_relation(db: Session, relation_ids: list[uuid.UUID] | None = None) -> dict[str, int]:
    """关系 id → 支撑文献里最早的一年。

    `relation_ids` 为空表示全量。传入时只解析这些关系，省掉无关的 JSON。
    """
    stmt = select(GraphRelation.id, GraphRelation.evidence)
    if relation_ids:
        stmt = stmt.where(GraphRelation.id.in_(relation_ids))

    year_of = _year_by_document(db)
    if not year_of:
        return {}

    result: dict[str, int] = {}
    for rel_id, raw in db.execute(stmt).all():
        years: list[int] = []
        for item in _evidence_items(raw):
            year = year_of.get(str(item.get("document_id") or "").replace("-", ""))
            if year is not None:
                years.append(year)
        if years:
            result[str(rel_id)] = min(years)
    return result


def _evidence_items(raw: Any) -> list[dict[str, Any]]:
    """把 `evidence` 字段安全地读成 dict 列表。

    `evidence` 是 JSON 文本列（历史数据里也可能是已解析的 list）。
    解析失败一律当空 —— 一条脏证据不该让整张图打不开。
    """
    if not raw:
        return []
    data = raw
    if isinstance(raw, (str, bytes)):
        import json

        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def year_index(db: Session, ontology: str | None = None) -> dict[str, Any]:
    """年份分布 + 上下界（B7-5 滑块用）。

    ## `ontology` 为什么在这里也要生效

    实测演示库：29 篇 `year=2026` 的文献是一次金融批量导入，
    它们的 77 条关系会在 2026 形成一根**假高峰**（图上看着专业、结论是错的）。
    按本体切开之后，材料那条曲线的形状才是真实的（2004–2025、14 个年份档）。

    不传 `ontology` 时如实返回两套混合 —— 但前端默认按材料本体展示。
    """
    allowed = ONTOLOGY_ENTITY_TYPES.get(ontology or "")
    stmt = select(GraphRelation.id, GraphRelation.subject_id, GraphRelation.object_id, GraphRelation.evidence)
    rows = db.execute(stmt).all()

    if allowed:
        # 只保留两端实体都属于该本体的关系（与 subgraph 的筛法一致）
        type_of = dict(
            db.execute(select(GraphEntity.id, GraphEntity.entity_type)).all()
        )
        rows = [
            row
            for row in rows
            if type_of.get(row.subject_id) in allowed and type_of.get(row.object_id) in allowed
        ]

    year_of = _year_by_document(db)
    buckets: dict[int, int] = {}
    without = 0
    for _rid, _sid, _oid, raw in rows:
        years = [
            year_of[str(item.get("document_id") or "").replace("-", "")]
            for item in _evidence_items(raw)
            if str(item.get("document_id") or "").replace("-", "") in year_of
        ]
        if not years:
            without += 1
            continue
        buckets[min(years)] = buckets.get(min(years), 0) + 1

    return {
        "buckets": [{"year": y, "relations": buckets[y]} for y in sorted(buckets)],
        "relations_with_year": sum(buckets.values()),
        "year_from": min(buckets) if buckets else None,
        "year_to": max(buckets) if buckets else None,
        "relations_without_year": without,
    }


# ---------------- D-1 子图（仅供可视化，不参与建图） ----------------


def subgraph(
    db: Session,
    *,
    center_id: uuid.UUID | None = None,
    max_nodes: int = 80,
    ontology: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
) -> dict[str, Any]:
    """取用于可视化的子图。

    两种模式：

    - 指定 `center_id`：取该实体的一跳邻域（中心 + 直接相连的实体及其关系）；
    - 不指定：按**度数**（相连关系数）取前 `max_nodes` 个实体，展示图谱主干。

    规模封顶是硬要求。真实库（2538 篇文献）的关系数是演示库的数十倍，
    一次性把全图丢给浏览器会直接卡死；`truncated` 如实告知是否被截断。

    只读：不写库、不改建图结果，因此可以安全地在 1846 行的 graph.py 之外独立演进。

    ## 年份区间（B7-5）为什么必须在**取子图之前**生效

    按度数取 top-N 再在结果里按年份筛，会让早期年份永远空白：
    2004 年的关系度数天然很低，进不了 top-120，滑过去一个节点都没有。
    所以先按年份筛关系、再在剩下的关系上算度数 —— 每个区间都有自己的主干。

    没有年份证据的关系在指定区间时**一律排除**：它们不属于任何一年，
    保留下来会让「2004 年」里混进不知道哪年的边。
    """
    limit = max(5, min(int(max_nodes), 300))
    years_given = year_from is not None or year_to is not None

    # 年份区间先把关系筛出来（B7-5）。**在算度数之前做** —— 见 docstring。
    rel_filter: list[uuid.UUID] | None = None
    if years_given:
        year_map = first_year_by_relation(db)
        picked: list[uuid.UUID] = []
        for rel_id_str, year in year_map.items():
            if year_from is not None and year < year_from:
                continue
            if year_to is not None and year > year_to:
                continue
            try:
                picked.append(uuid.UUID(rel_id_str))
            except ValueError:
                continue
        if not picked:
            # 该区间没有任何关系：返回空图而不是「退回全图」。
            # 退回全图会让用户以为滑块没生效。
            return {
                "nodes": [],
                "edges": [],
                "center_id": str(center_id) if center_id is not None else None,
                "truncated": False,
                "total_nodes": 0,
                "total_edges": 0,
                "limit": limit,
            }
        rel_filter = picked

    if center_id is not None:
        center = get_entity(db, center_id)
        center_stmt = select(GraphRelation).where(
            or_(
                GraphRelation.subject_id == center.id,
                GraphRelation.object_id == center.id,
            )
        )
        if rel_filter is not None:
            center_stmt = center_stmt.where(GraphRelation.id.in_(rel_filter))
        relations = list(
            db.scalars(
                center_stmt.order_by(GraphRelation.support_count.desc()).limit(limit * 4)
            ).all()
        )
        node_ids = {center.id}
        for row in relations:
            node_ids.add(row.subject_id)
            node_ids.add(row.object_id)
        # 邻居过多时按关系强度保留前若干个，中心节点始终在
        if len(node_ids) > limit:
            ordered: list[uuid.UUID] = [center.id]
            for row in relations:
                for candidate in (row.subject_id, row.object_id):
                    if candidate not in ordered:
                        ordered.append(candidate)
                    if len(ordered) >= limit:
                        break
                if len(ordered) >= limit:
                    break
            node_ids = set(ordered)
        truncated = len(node_ids) >= limit
    else:
        center = None
        # 度数 = 作为主语的关系数 + 作为宾语的关系数。
        # 年份筛选时度数只按**区间内的关系**算，否则「度数」反映的是全时代
        # 的热度，而画面上只有那几年的边 —— 节点大小与连线数会对不上。
        out_stmt = select(GraphRelation.subject_id, func.count()).group_by(
            GraphRelation.subject_id
        )
        in_stmt = select(GraphRelation.object_id, func.count()).group_by(GraphRelation.object_id)
        if rel_filter is not None:
            out_stmt = out_stmt.where(GraphRelation.id.in_(rel_filter))
            in_stmt = in_stmt.where(GraphRelation.id.in_(rel_filter))
        out_degree = dict(db.execute(out_stmt).all())
        in_degree = dict(db.execute(in_stmt).all())
        degree: dict[uuid.UUID, int] = {}
        for key, value in out_degree.items():
            degree[key] = degree.get(key, 0) + int(value)
        for key, value in in_degree.items():
            degree[key] = degree.get(key, 0) + int(value)
        ranked = sorted(degree.items(), key=lambda item: (-item[1], str(item[0])))
        if ontology:
            allowed = ONTOLOGY_ENTITY_TYPES.get(ontology)
            if allowed:
                # 先过类型再过 top-N：否则 80 个名额会被材料全占满
                allowed_ids = set(
                    db.scalars(
                        select(GraphEntity.id).where(GraphEntity.entity_type.in_(list(allowed)))
                    ).all()
                )
                ranked = [item for item in ranked if item[0] in allowed_ids]
        node_ids = {node_id for node_id, _count in ranked[:limit]}
        truncated = len(ranked) > limit
        relations = []
        if node_ids:
            rel_stmt = select(GraphRelation).where(
                GraphRelation.subject_id.in_(list(node_ids)),
                GraphRelation.object_id.in_(list(node_ids)),
            )
            if rel_filter is not None:
                rel_stmt = rel_stmt.where(GraphRelation.id.in_(rel_filter))
            relations = list(
                db.scalars(
                    rel_stmt.order_by(GraphRelation.support_count.desc()).limit(limit * 6)
                ).all()
            )

    entities = {
        item.id: item
        for item in db.scalars(select(GraphEntity).where(GraphEntity.id.in_(list(node_ids)))).all()
    }

    # 年份（B7-5）：先按关系算，再让每个实体取它所连边里最早的那个。
    # 一次批量解析，不逐节点查库 —— 80 个节点逐个解析 JSON 会多 80 次往返。
    relation_years = first_year_by_relation(db, [row.id for row in relations])
    first_year_of_node: dict[uuid.UUID, int] = {}
    for row in relations:
        year = relation_years.get(str(row.id))
        if year is None:
            continue
        for endpoint in (row.subject_id, row.object_id):
            current = first_year_of_node.get(endpoint)
            if current is None or year < current:
                first_year_of_node[endpoint] = year

    nodes = [
        {
            "id": str(item.id),
            "name": item.display_name,
            "type": item.entity_type,
            "degree": degree.get(item.id, 0) if center_id is None else 0,
            "mentions": item.mention_count,
            "first_year": first_year_of_node.get(item.id),
        }
        for item in entities.values()
    ]
    # 有中心时度数现算，避免为了显示节点大小再跑一次全表聚合
    if center_id is not None:
        counts: dict[uuid.UUID, int] = {}
        for row in relations:
            counts[row.subject_id] = counts.get(row.subject_id, 0) + 1
            counts[row.object_id] = counts.get(row.object_id, 0) + 1
        for node in nodes:
            node["degree"] = counts.get(uuid.UUID(node["id"]), 0)

    edges = [
        {
            "id": str(row.id),
            "source": str(row.subject_id),
            "target": str(row.object_id),
            "predicate": row.predicate,
            "bidirectional": bool(getattr(row, "bidirectional", False)),
            "support_count": row.support_count,
            "first_year": relation_years.get(str(row.id)),
        }
        for row in relations
        if row.subject_id in entities and row.object_id in entities
    ]

    return {
        "nodes": nodes,
        "edges": edges,
        "center_id": str(center.id) if center is not None else None,
        "truncated": truncated,
        "total_nodes": len(entities),
        "total_edges": len(edges),
        "limit": limit,
    }
