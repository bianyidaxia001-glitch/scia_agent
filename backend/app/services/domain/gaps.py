"""研究空白发现器（P5，2026-12-16）——**纯查询，不改库**。

## 它是什么

在知识图谱里找「**两个实体有共同邻居、但彼此间没有直接边**」的组合：

    X ── A ── Y        而 X 与 Y 之间没有边
    X ── B ── Y        → 候选：「X 与 Y 之间还没有直接关系边（共同关联：A、B）」

按「共同邻居数 ↓ → 两者文献数之和 ↓ → 名称 ↑」排序取前 N（默认 10）。

## 三条边界（`GAP_NOTE` 会随接口返回，前端照抄）

1. **只出候选，不下结论**：没有直接边 ≠ 没人研究过。可能只是这批文献没抽到、
   或用了别的说法（同义异名没合并）。所以每条是「线索」，不是「创新点」。
2. **不调大模型、不写库**：读关系表 → 内存里算一遍。同一份图谱两次调用结果一样
   （排序有确定性 tie-break）。
3. **`min_common` 默认 2**：只共享 1 个邻居的对里大量是「同一个 hub 的兄弟节点」
   （都挂在「audit fees」下），实测 574 组里 547 组属于这类 → 噪音大；≥2 只剩 27 组。

## 复杂度

对每个节点把邻居两两配对：`O(Σ deg²)`。当前图谱 1011 实体 / 427 关系、最大度 20 →
不到十万次集合查询，实测 <10ms。将来若涨到十万级边，需要改成「邻居集合求交集」的
稀疏做法 —— 现在不做（不为没发生的规模提前优化）。
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import GraphEntity, GraphRelation

#: 默认最少共享几个邻居才算候选（理由见模块 docstring 第 3 条）
DEFAULT_MIN_COMMON = 2

#: 默认返回条数
DEFAULT_LIMIT = 10

#: 每条候选里最多列出几个共同邻居（更多的用 `common_count` 表达，前端显示「等 N 个」）
MAX_COMMON_LISTED = 6

#: 固定说明（与 docstring 第 1 条同义；接口返回它，前端不用自己写一份）
GAP_NOTE = (
    "候选来自图谱结构：两个实体有共同邻居、但彼此没有直接关系边。"
    "没有直接边不等于没人研究过（可能只是这批文献没抽到，或用了别的说法）——"
    "这里只出线索，不下「这是创新点」的结论。"
)


def _load_graph(db: Session) -> tuple[dict[str, GraphEntity], list[tuple[str, str]]]:
    """读全量实体与关系（关系只取端点）。

    自环与「端点不在实体表」的脏数据跳过（正常不会有；合并映射取消后可能有残留）。
    """
    entities = {str(row.id): row for row in db.scalars(select(GraphEntity)).all()}
    pairs: list[tuple[str, str]] = []
    for subject_id, object_id in db.execute(
        select(GraphRelation.subject_id, GraphRelation.object_id)
    ).all():
        left, right = str(subject_id), str(object_id)
        if left == right or left not in entities or right not in entities:
            continue
        pairs.append((left, right))
    return entities, pairs


def find_gaps(
    db: Session,
    *,
    limit: int = DEFAULT_LIMIT,
    min_common: int = DEFAULT_MIN_COMMON,
) -> dict[str, Any]:
    """返回 `{candidates, total_candidates, entity_total, relation_total, ...}`。

    `candidates` 按（共同邻居数 ↓，文献数之和 ↓，名称 ↑）排好序并截到 `limit`。
    """
    entities, pairs = _load_graph(db)

    # 无向邻接表：一条 subject→object 的边在两端都算邻居
    adjacency: dict[str, set[str]] = defaultdict(set)
    for left, right in pairs:
        adjacency[left].add(right)
        adjacency[right].add(left)

    # 两两配对：某节点的两个邻居之间**没有直接边** → 记一次「共同邻居」
    common_by_pair: dict[tuple[str, str], set[str]] = defaultdict(set)
    for middle, neighbors in adjacency.items():
        if len(neighbors) < 2:
            continue
        for left, right in combinations(sorted(neighbors), 2):
            if right in adjacency[left]:
                continue  # 已有直接边 → 不是空白候选
            common_by_pair[(left, right)].add(middle)

    scored: list[tuple[tuple[str, str], set[str]]] = [
        (pair, common) for pair, common in common_by_pair.items() if len(common) >= min_common
    ]
    scored.sort(
        key=lambda item: (
            -len(item[1]),
            -(
                int(entities[item[0][0]].document_count or 0)
                + int(entities[item[0][1]].document_count or 0)
            ),
            entities[item[0][0]].display_name,
            entities[item[0][1]].display_name,
        )
    )

    picked = scored[: max(0, limit)]
    return {
        "candidates": [_candidate_payload(entities, pair, common) for pair, common in picked],
        "total_candidates": len(scored),
        "entity_total": len(entities),
        "relation_total": len(pairs),
        "min_common": min_common,
        "limit": limit,
        "note": GAP_NOTE,
    }


def _brief(entity: GraphEntity) -> dict[str, Any]:
    return {
        "id": str(entity.id),
        "name": entity.display_name,
        "entity_type": entity.entity_type,
        "document_count": int(entity.document_count or 0),
    }


def _candidate_payload(
    entities: dict[str, GraphEntity], pair: tuple[str, str], common: set[str]
) -> dict[str, Any]:
    """一条候选 → 可 JSON 化的对象。"""
    left, right = entities[pair[0]], entities[pair[1]]
    ordered = sorted(common, key=lambda node: (-int(entities[node].document_count or 0), node))
    common_payload = [_brief(entities[node]) for node in ordered[:MAX_COMMON_LISTED]]

    names = [entry["name"] for entry in common_payload[:4]]
    suffix = " 等" if len(common) > len(names) else ""
    return {
        "left": _brief(left),
        "right": _brief(right),
        "common_count": len(common),
        "common_neighbors": common_payload,
        "document_total": int(left.document_count or 0) + int(right.document_count or 0),
        "reason": (
            f"{left.display_name} 与 {right.display_name} 之间还没有直接关系边"
            f"（共同关联：{'、'.join(names)}{suffix}）"
        ),
    }
