"""图谱查询扩展的单元测试。

覆盖四件事：字面命中、最长优先、邻居取词、无命中不猜。
这些用例不依赖真实演示库（构造最小图），保证换语料后仍然可跑。
"""

from __future__ import annotations

import uuid

from app.models.domain import GraphEntity, GraphRelation
from app.services import graph_expansion


def _entity(db, name: str, entity_type: str = "property") -> GraphEntity:
    entity = GraphEntity(
        id=uuid.uuid4(),
        entity_type=entity_type,
        canonical_name=name,
        normalized_name=name.lower(),
        display_name=name,
        attributes={},
    )
    db.add(entity)
    return entity


def _relation(db, subject: GraphEntity, obj: GraphEntity, predicate: str = "influences",
              confidence: float = 0.9, support: int = 3) -> GraphRelation:
    relation = GraphRelation(
        id=uuid.uuid4(),
        subject_id=subject.id,
        object_id=obj.id,
        predicate=predicate,
        confidence=confidence,
        support_count=support,
        evidence=[],
    )
    db.add(relation)
    return relation


def test_expands_matched_entity_to_english(db):
    """查询里出现实体名 → 用双语词典给出英文检索词。"""
    _entity(db, "残余应力")
    db.commit()

    assert graph_expansion.expand_from_graph(db, "激光粉末床熔融 残余应力") == ["residual stress"]


def test_longest_match_wins(db):
    """「孔隙率」命中时不应再被「孔隙」重复命中。"""
    _entity(db, "孔隙", "defect")
    _entity(db, "孔隙率")
    db.commit()

    terms = graph_expansion.expand_from_graph(db, "孔隙率 偏高")

    assert terms == ["porosity"], terms


def test_neighbor_entity_is_added(db):
    """命中实体的直接邻居会补进来，排在命中实体之后。"""
    stress = _entity(db, "残余应力")
    defect = _entity(db, "孔隙", "defect")
    db.add_all([stress, defect])
    db.flush()
    _relation(db, stress, defect)
    db.commit()

    terms = graph_expansion.expand_from_graph(db, "残余应力")

    assert terms[0] == "residual stress"
    assert "porosity" in terms


def test_no_match_returns_empty(db):
    """实体没在查询里字面出现时不扩展 —— 宁可少扩展，也不引入噪音。"""
    _entity(db, "残余应力")
    db.commit()

    assert graph_expansion.expand_from_graph(db, "金融市场一体化 企业合规") == []


def test_entity_without_english_mapping_is_skipped(db):
    """查不到英文的实体直接跳过，不把中文塞进英文语料的检索词。"""
    _entity(db, "某个词典里没有的词")
    db.commit()

    assert graph_expansion.expand_from_graph(db, "某个词典里没有的词") == []


def test_result_is_capped(db):
    """邻居再多也要受上限约束，避免一次带进一堆弱相关概念。"""
    root = _entity(db, "残余应力")
    db.add(root)
    db.flush()
    for name in ("孔隙", "裂纹", "显微硬度", "抗拉强度"):
        child = _entity(db, name)
        db.add(child)
        db.flush()
        _relation(db, root, child)
    db.commit()

    terms = graph_expansion.expand_from_graph(db, "残余应力")

    assert len(terms) <= graph_expansion.MAX_GRAPH_TERMS
