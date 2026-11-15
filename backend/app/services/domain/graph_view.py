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


# ---------------- D-1 子图（仅供可视化，不参与建图） ----------------


def subgraph(
    db: Session,
    *,
    center_id: uuid.UUID | None = None,
    max_nodes: int = 80,
    ontology: str | None = None,
) -> dict[str, Any]:
    """取用于可视化的子图。

    两种模式：

    - 指定 `center_id`：取该实体的一跳邻域（中心 + 直接相连的实体及其关系）；
    - 不指定：按**度数**（相连关系数）取前 `max_nodes` 个实体，展示图谱主干。

    规模封顶是硬要求。真实库（2538 篇文献）的关系数是演示库的数十倍，
    一次性把全图丢给浏览器会直接卡死；`truncated` 如实告知是否被截断。

    只读：不写库、不改建图结果，因此可以安全地在 1846 行的 graph.py 之外独立演进。
    """
    limit = max(5, min(int(max_nodes), 300))

    if center_id is not None:
        center = get_entity(db, center_id)
        relations = list(
            db.scalars(
                select(GraphRelation)
                .where(
                    or_(
                        GraphRelation.subject_id == center.id,
                        GraphRelation.object_id == center.id,
                    )
                )
                .order_by(GraphRelation.support_count.desc())
                .limit(limit * 4)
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
        # 度数 = 作为主语的关系数 + 作为宾语的关系数
        out_degree = dict(
            db.execute(
                select(GraphRelation.subject_id, func.count()).group_by(GraphRelation.subject_id)
            ).all()
        )
        in_degree = dict(
            db.execute(
                select(GraphRelation.object_id, func.count()).group_by(GraphRelation.object_id)
            ).all()
        )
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
            relations = list(
                db.scalars(
                    select(GraphRelation)
                    .where(
                        GraphRelation.subject_id.in_(list(node_ids)),
                        GraphRelation.object_id.in_(list(node_ids)),
                    )
                    .order_by(GraphRelation.support_count.desc())
                    .limit(limit * 6)
                ).all()
            )

    entities = {
        item.id: item
        for item in db.scalars(select(GraphEntity).where(GraphEntity.id.in_(list(node_ids)))).all()
    }

    nodes = [
        {
            "id": str(item.id),
            "name": item.display_name,
            "type": item.entity_type,
            "degree": degree.get(item.id, 0) if center_id is None else 0,
            "mentions": item.mention_count,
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
