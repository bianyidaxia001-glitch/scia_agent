"""图谱子图（D-1）的用例。

核心是两条硬约束：
- **规模封顶**：给多少节点都不能超（真实库关系数是演示库数十倍）；
- **截断要如实标记**：不能让前端以为"这就是全图"。
"""

from __future__ import annotations

import uuid

from app.models.domain import GraphEntity, GraphRelation
from app.services.domain import graph_view as graph


def _entity(db, name: str, *, entity_type: str = "material", mentions: int = 3):
    item = GraphEntity(
        entity_type=entity_type,
        canonical_name=name,
        normalized_name=name.lower(),
        display_name=name,
        attributes={},
        mention_count=mentions,
        document_count=1,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _relation(db, subject, obj, predicate: str = "has_defect", support: int = 1):
    row = GraphRelation(
        subject_id=subject.id,
        object_id=obj.id,
        predicate=predicate,
        polarity=1,
        support_count=support,
        confidence=0.8,
        evidence=[],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_empty_graph_returns_empty(db, make_user):
    result = graph.subgraph(db)
    assert result["nodes"] == []
    assert result["edges"] == []
    assert result["truncated"] is False


def test_degree_mode_picks_hub(db, make_user):
    """按度数模式应把连边最多的实体排在最前。"""
    hub = _entity(db, "激光熔覆")
    leaves = [_entity(db, f"缺陷{i}", entity_type="defect") for i in range(4)]
    for leaf in leaves:
        _relation(db, hub, leaf)

    result = graph.subgraph(db, max_nodes=10)

    names = {node["name"] for node in result["nodes"]}
    assert "激光熔覆" in names
    hub_node = next(node for node in result["nodes"] if node["name"] == "激光熔覆")
    assert hub_node["degree"] == 4
    assert len(result["edges"]) == 4


def test_center_mode_returns_one_hop(db, make_user):
    """中心模式只返回中心的一跳邻域，不拉远房亲戚。"""
    center = _entity(db, "中心实体")
    near = _entity(db, "近邻")
    far = _entity(db, "远端")
    _relation(db, center, near)
    _relation(db, near, far)  # 与 center 相隔两跳

    result = graph.subgraph(db, center_id=center.id, max_nodes=10)

    names = {node["name"] for node in result["nodes"]}
    assert "中心实体" in names
    assert "近邻" in names
    assert "远端" not in names
    assert result["center_id"] == str(center.id)


def test_max_nodes_is_enforced(db, make_user):
    """规模封顶：造 20 个实体，限制 6 个就必须只有 6 个。"""
    hub = _entity(db, "超级中心")
    for index in range(20):
        leaf = _entity(db, f"叶子{index}", entity_type="defect")
        _relation(db, hub, leaf)

    result = graph.subgraph(db, max_nodes=6)

    assert len(result["nodes"]) <= 6
    assert result["truncated"] is True


def test_max_nodes_clamped_to_upper_bound(db, make_user):
    """上限 300：传超大值也要被夹住，避免一次拉爆。"""
    hub = _entity(db, "中心")
    _relation(db, hub, _entity(db, "叶"))

    result = graph.subgraph(db, max_nodes=99999)
    assert result["limit"] == 300


def test_edges_only_between_returned_nodes(db, make_user):
    """边不得指向被截断掉的节点，否则前端会拿到悬空引用。"""
    hub = _entity(db, "中心")
    for index in range(10):
        _relation(db, hub, _entity(db, f"叶{index}", entity_type="defect"))

    result = graph.subgraph(db, max_nodes=5)
    node_ids = {node["id"] for node in result["nodes"]}
    for edge in result["edges"]:
        assert edge["source"] in node_ids
        assert edge["target"] in node_ids


def test_isolated_nodes_are_replaced(db, make_user):
    """N1-2：top-N 里「在子图里没有任何边」的节点要换成有边的（否则画出来是一堆散点）。

    构造：主枢纽 H 连 12 个叶子；旁支 X 连 2 个叶子。
    只按度数取 top-6 时，第 2 名是 X（度 2），而它两个邻居都排在 6 名外 → X 是孤点。
    重填后应把 X 换掉，结果里没有孤点、6 个节点、边都在。
    """
    hub = _entity(db, "主枢纽")
    for index in range(12):
        _relation(db, hub, _entity(db, f"主叶{index}", entity_type="defect"))
    side = _entity(db, "旁支")
    for index in range(2):
        _relation(db, side, _entity(db, f"旁叶{index}", entity_type="defect"))

    result = graph.subgraph(db, max_nodes=6)

    node_ids = {node["id"] for node in result["nodes"]}
    linked = set()
    for edge in result["edges"]:
        linked.add(edge["source"])
        linked.add(edge["target"])
    assert node_ids - linked == set(), "子图里不应有孤点"
    assert len(result["nodes"]) == 6
    # 6 个节点、0 个孤点 → 至少 3 条边（连通块 ≥2 个时可能只有 4 条；这里卡 ≥4）
    assert len(result["edges"]) >= 4


def test_unknown_center_is_404(db, make_user):
    import pytest

    from app.core.errors import ApiError

    with pytest.raises(ApiError):
        graph.subgraph(db, center_id=uuid.uuid4())
