"""研究空白发现器（P5，2026-12-16）的测试。

守五件事：

1. **口径**：两个实体共享 ≥ min_common 个邻居、彼此间**没有直接边** → 候选；
2. **直接边排除**：两点之间有任何一条边（无论方向、无论谓词）就不算候选；
3. **排序**：共同邻居数多者在前；同数时文献数之和大的在前；再同则按名称（确定性）；
4. **边界**：自环不参与；`min_common` 可调（1 能出更多、只会更多）；`limit` 截断但
   `total_candidates` 是截断前的数量；
5. **纯查询**：不写库（图谱表行数前后一致），不调大模型。
"""

from __future__ import annotations

import uuid

from app.models.domain import GraphEntity, GraphRelation

GRAPH = "/api/v1/domain/graph"
GAPS = "/api/v1/domain/graph/gaps"


def _entity(db, *, name: str, entity_type: str = "factor", documents: int = 0) -> GraphEntity:
    row = GraphEntity(
        entity_type=entity_type,
        canonical_name=name,
        normalized_name=name.lower(),
        display_name=name,
        document_count=documents,
        mention_count=documents,
        source="manual",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _rel(db, subject: GraphEntity, obj: GraphEntity, predicate: str = "affects") -> None:
    db.add(
        GraphRelation(
            subject_id=subject.id,
            object_id=obj.id,
            predicate=predicate,
            polarity=0,
            confidence=1.0,
            support_count=1,
            evidence=[],
        )
    )
    db.commit()


def _graph(db):
    """搭一个小图：X 与 Y 都连到 A、B（两个共同邻居），X 与 Y 之间没有边。

    Z 是干扰项：Z 与 A 有边，但 Z 与 X 有直接边 → 不进候选。
    """
    x = _entity(db, name="数字化转型", documents=5)
    y = _entity(db, name="融资约束", documents=8)
    a = _entity(db, name="信息不对称", entity_type="mechanism", documents=3)
    b = _entity(db, name="代理成本", entity_type="mechanism", documents=2)
    _rel(db, x, a)
    _rel(db, y, a)
    _rel(db, x, b)
    _rel(db, y, b)
    return x, y, a, b


class TestFindGaps:
    def test_common_neighbors_pair_is_candidate(self, client, db, make_user, bearer):
        user = make_user()
        x, y, a, b = _graph(db)

        response = client.get(GAPS, headers=bearer(user))
        assert response.status_code == 200
        body = response.json()
        names = {frozenset((c["left"]["name"], c["right"]["name"])) for c in body["candidates"]}
        assert frozenset(("数字化转型", "融资约束")) in names

        hit = next(
            c
            for c in body["candidates"]
            if frozenset((c["left"]["name"], c["right"]["name"]))
            == frozenset(("数字化转型", "融资约束"))
        )
        assert hit["common_count"] == 2
        assert {n["name"] for n in hit["common_neighbors"]} == {"信息不对称", "代理成本"}
        assert hit["document_total"] == 13  # 5 + 8
        assert "还没有直接关系边" in hit["reason"]
        assert "数字化转型" in hit["reason"] and "融资约束" in hit["reason"]

    def test_direct_edge_excludes_pair(self, client, db, make_user, bearer):
        user = make_user()
        x, y, a, b = _graph(db)
        _rel(db, x, y)  # 加一条直接边 → 不再候选

        body = client.get(GAPS, headers=bearer(user)).json()
        pairs = {frozenset((c["left"]["name"], c["right"]["name"])) for c in body["candidates"]}
        assert frozenset(("数字化转型", "融资约束")) not in pairs

    def test_direct_edge_in_reverse_direction_also_excludes(self, client, db, make_user, bearer):
        user = make_user()
        x, y, a, b = _graph(db)
        _rel(db, y, x, predicate="uses")  # 反方向也算有直接边

        body = client.get(GAPS, headers=bearer(user)).json()
        pairs = {frozenset((c["left"]["name"], c["right"]["name"])) for c in body["candidates"]}
        assert frozenset(("数字化转型", "融资约束")) not in pairs

    def test_min_common_default_two_filters_single_shared_neighbor(self, client, db, make_user, bearer):
        """只共享 1 个邻居的两点默认不出（噪音）；显式 min_common=1 才出。"""
        user = make_user()
        p = _entity(db, name="甲")
        q = _entity(db, name="乙")
        hub = _entity(db, name="共同枢纽", entity_type="metric")
        _rel(db, p, hub)
        _rel(db, q, hub)

        default_body = client.get(GAPS, headers=bearer(user)).json()
        assert frozenset(("甲", "乙")) not in {
            frozenset((c["left"]["name"], c["right"]["name"])) for c in default_body["candidates"]
        }

        loose = client.get(GAPS, params={"min_common": 1}, headers=bearer(user)).json()
        assert frozenset(("甲", "乙")) in {
            frozenset((c["left"]["name"], c["right"]["name"])) for c in loose["candidates"]
        }

    def test_ordering_common_count_then_documents(self, client, db, make_user, bearer):
        user = make_user()
        # 一对共享 3 个邻居；另一对共享 2 个邻居
        u1, v1 = _entity(db, name="U1", documents=1), _entity(db, name="V1", documents=1)
        for i in range(3):
            hub = _entity(db, name=f"H1{i}", entity_type="metric")
            _rel(db, u1, hub)
            _rel(db, v1, hub)
        u2, v2 = _entity(db, name="U2", documents=50), _entity(db, name="V2", documents=50)
        for i in range(2):
            hub = _entity(db, name=f"H2{i}", entity_type="metric")
            _rel(db, u2, hub)
            _rel(db, v2, hub)

        body = client.get(GAPS, headers=bearer(user)).json()
        pairs = [frozenset((c["left"]["name"], c["right"]["name"])) for c in body["candidates"]]
        assert pairs.index(frozenset(("U1", "V1"))) < pairs.index(frozenset(("U2", "V2")))

    def test_same_common_count_then_documents_desc(self, client, db, make_user, bearer):
        user = make_user()
        low_a, low_b = _entity(db, name="低A", documents=1), _entity(db, name="低B", documents=1)
        high_a, high_b = _entity(db, name="高A", documents=9), _entity(db, name="高B", documents=9)
        for i in range(2):
            hub = _entity(db, name=f"枢纽{i}", entity_type="metric")
            _rel(db, low_a, hub)
            _rel(db, low_b, hub)
            _rel(db, high_a, hub)
            _rel(db, high_b, hub)

        body = client.get(GAPS, headers=bearer(user)).json()
        pairs = [frozenset((c["left"]["name"], c["right"]["name"])) for c in body["candidates"]]
        assert pairs.index(frozenset(("高A", "高B"))) < pairs.index(frozenset(("低A", "低B")))

    def test_limit_truncates_but_total_is_before_limit(self, client, db, make_user, bearer):
        user = make_user()
        # 4 个实体都连到同一对 hub，彼此没边 → C(4,2)=6 组候选
        hubs = [_entity(db, name=f"共{i}", entity_type="metric") for i in range(2)]
        nodes = [_entity(db, name=f"结点{i}") for i in range(4)]
        for node in nodes:
            for hub in hubs:
                _rel(db, node, hub)
        # 两个 hub 之间拉一条边：否则它们自己也互为候选（共享 4 个邻居），total 会多 1
        _rel(db, hubs[0], hubs[1])

        body = client.get(GAPS, params={"limit": 2}, headers=bearer(user)).json()
        assert len(body["candidates"]) == 2
        assert body["total_candidates"] == 6
        assert body["limit"] == 2

    def test_response_has_scale_and_note(self, client, db, make_user, bearer):
        user = make_user()
        _graph(db)
        body = client.get(GAPS, headers=bearer(user)).json()
        assert body["entity_total"] == 4
        assert body["relation_total"] == 4
        assert body["min_common"] == 2
        assert "不等于没人研究过" in body["note"]

    def test_query_does_not_mutate_graph(self, client, db, make_user, bearer):
        """纯查询：调用前后实体、关系行数不变。"""
        user = make_user()
        _graph(db)
        before = (db.query(GraphEntity).count(), db.query(GraphRelation).count())
        client.get(GAPS, headers=bearer(user))
        client.get(GAPS, params={"min_common": 1, "limit": 50}, headers=bearer(user))
        after = (db.query(GraphEntity).count(), db.query(GraphRelation).count())
        assert before == after

    def test_empty_graph_returns_empty(self, client, db, make_user, bearer):
        user = make_user()
        body = client.get(GAPS, headers=bearer(user)).json()
        assert body["candidates"] == []
        assert body["total_candidates"] == 0

    def test_self_loop_ignored(self, client, db, make_user, bearer):
        """自环不该让实体自己成为候选对（也不该让两个实体共享一个『自己』的邻居）。"""
        user = make_user()
        a, b = _entity(db, name="自环A"), _entity(db, name="自环B")
        _rel(db, a, a)
        _rel(db, a, b)
        body = client.get(GAPS, params={"min_common": 1}, headers=bearer(user)).json()
        names = {n for c in body["candidates"] for n in (c["left"]["name"], c["right"]["name"])}
        assert names == set()

    def test_requires_login(self, client):
        assert client.get(GAPS).status_code == 401

    def test_min_common_out_of_range_is_422(self, client, make_user, bearer):
        user = make_user()
        assert client.get(GAPS, params={"min_common": 0}, headers=bearer(user)).status_code == 422
        assert client.get(GAPS, params={"limit": 0}, headers=bearer(user)).status_code == 422
