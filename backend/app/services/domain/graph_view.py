"""图谱的可视化子图（只读，不参与建图）。

## 为什么单独成文件

`graph.py` 已经有 1846 行，承担了建图、合并、锁定、路径推理等多类职责。
子图查询与它们没有共享状态，唯一依赖是 `get_entity` 与两个 ORM 模型，
因此单独拆出：既让建图逻辑的阅读面变小，也让"可视化相关改动"不会碰到建图代码。

依赖方向是单向的（graph_view → graph），不存在循环导入。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.domain import GraphEntity, GraphRelation
from app.services.domain import finance_ontology
from app.services.domain.graph import get_entity

logger = logging.getLogger(__name__)

#: 两套本体的实体类型集合（**只剩历史语义，不再参与筛本体**）。
#:
#: 2026-12-09（C4）之前，`_build_ontology_entity_types()` 用这两个常量做
#: 「旧 key 别名」：`ontology=material` / `finance` 都能筛。
#: 别名删掉之后它们没有调用点了 —— 保留是为了别处按名称引用时不必连带改，
#: 但**别再拿它们做筛选**：真正的类型集合来自注册表
#: （`ontology_adapters.registry()`），这两份是手抄的，会与本体定义漂移。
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


def _build_ontology_entity_types() -> dict[str, frozenset[str]]:
    """从本体注册表**生成** id → 类型集合，不再手写。

    ## 为什么必须动态生成（2026-12-09 实测踩到）

    原先这里硬编码 `{"material": …, "finance": …}`。B9-9 把本体 id 改成语义化的
    `additive` / `corporate_finance` / `generic` 后，这个字典**没跟着改** ——
    于是传 `ontology=additive` 时 `.get()` 返回 None，筛选被静默跳过，
    三个本体返回**完全相同**的 50 节点 / 244 边。

    用户看到的是「筛选器点了没反应」，日志里一个字都没有。

    ## 旧 key 别名已删除（C4，2026-12-09）

    曾经这里有 `out.setdefault("material", …)` / `("finance", …)` 两行，
    让前端「慢慢迁」。**但别名本身就是"两套口径"的宿主** —— 留着它，
    `material` 与 `additive` 会长期并存，改一次本体名要记两个地方。

    删除条件当时写着「前端改成读注册表后删」。已达成：
    `GraphPanel.vue` 的选项/标签/类型清单全部来自 `/domain/ontology`，
    `api/domain.ts` 的 `ontology?: "material" | "finance"` 也放开了。
    `test_graph_timeline.py` 里 4 处旧 key 一并改成 `additive` / `corporate_finance`。

    ⚠️ 如果将来又要"兼容一段时间"：**别再用 setdefault 加别名**，
    那会让「认不出的 key 返回空集」这条最重要的语义（见下）失效 ——
    别名是"认得出"，而空集是"筛不到"，两者必须能区分。

    ## 认不出的 key 怎么办

    **返回空集**（→ 空图），不返回 None（→ 全图）。
    宁可显示"筛不到"，也不要显示"全部"让用户以为筛过了 ——
    前者是可见的错，后者是静默的错。
    """
    from app.services.domain import ontology_adapters

    out: dict[str, frozenset[str]] = {}
    for spec in ontology_adapters.registry().all():
        out[spec.id] = frozenset(e.id for e in spec.entity_types)
    return out


ONTOLOGY_ENTITY_TYPES: dict[str, frozenset[str]] = _build_ontology_entity_types()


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

#: 孤立点重填的最大轮数。演示库实测 13 轮收敛（120 个名额、0 孤点）；
#: 上限只为防「图特别稀疏时换不干净」的极端情况无限循环。
_REFILL_MAX_ROUNDS = 40


def _pick_connected(
    db: Session,
    ranked_ids: list[uuid.UUID],
    limit: int,
    rel_filter: list[uuid.UUID] | None,
) -> set[uuid.UUID]:
    """从按度数排好序的候选里取前 `limit` 个，并把「在子图里是孤点」的换掉（N1-2）。

    ## 为什么不能直接取 top-N（2026-12-16 实测）

    一个节点可能**所有邻居都排在 N 之外** —— 它在画面上就是个孤点。
    演示库实测：top-120 里 44 个孤点（37%），59 条边；画出来是一堆散点不是一张网。

    ## 做法

    取 top-N → 查「两端都在子图内」的边 → 没有边的节点丢掉、从候选池顺延补满 →
    再来一轮。演示库 13 轮后：**孤点 0 / 120 节点 / 109 条边**（改前 59 条）。

    候选池用尽时保留现状（孤点比空图好）—— 下面 `break` 前不删人。
    """
    if limit <= 0 or not ranked_ids:
        return set()
    chosen: list[uuid.UUID] = list(ranked_ids[:limit])
    cursor = len(chosen)
    for _ in range(_REFILL_MAX_ROUNDS):
        if not chosen:
            break
        stmt = select(GraphRelation.subject_id, GraphRelation.object_id).where(
            GraphRelation.subject_id.in_(chosen),
            GraphRelation.object_id.in_(chosen),
        )
        if rel_filter is not None:
            stmt = stmt.where(GraphRelation.id.in_(rel_filter))
        linked: set[uuid.UUID] = set()
        for subject_id, object_id in db.execute(stmt).all():
            linked.add(subject_id)
            linked.add(object_id)
        isolated = [node for node in chosen if node not in linked]
        if not isolated:
            break
        if cursor >= len(ranked_ids):
            # 候选池用尽：没得换。停在当前选择（保留孤点也比空图强）
            break
        drop = set(isolated)
        chosen = [node for node in chosen if node not in drop]
        while len(chosen) < limit and cursor < len(ranked_ids):
            chosen.append(ranked_ids[cursor])
            cursor += 1
    return set(chosen)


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
            if allowed is None:
                # 认不出的本体 id → 空图，**不要退回全图**。
                # 退回全图会让用户以为筛过了（静默的错），空图至少看得见。
                logger.warning(
                    "子图筛选收到未知本体 id=%r，可选：%s",
                    ontology, sorted(ONTOLOGY_ENTITY_TYPES),
                )
                allowed = frozenset()
            # 先过类型再过 top-N：否则 80 个名额会被材料全占满
            allowed_ids = set(
                db.scalars(
                    select(GraphEntity.id).where(GraphEntity.entity_type.in_(list(allowed)))
                ).all()
            ) if allowed else set()
            ranked = [item for item in ranked if item[0] in allowed_ids]
        # N1-2（2026-12-16）：不在 top-N 里「按度数盲取」，而是取完把子图内孤点换掉
        node_ids = _pick_connected(db, [node_id for node_id, _count in ranked], limit, rel_filter)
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
