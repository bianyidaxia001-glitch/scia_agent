"""apply_merge_mappings 的直接用例（服务层，不走 API / rebuild）。

背景（2026-11-21）：组员B T2 交付的 11 条映射是**跨类型**的
（parameter_value「粉末材料 AlSi10Mg」→ material），而官方函数原来把
target 也按映射记录的类型解析 —— 类型对不上就 skip。扩展后 target 先按
映射类型查、查不到全表按名解析。这两个用例守两件事：

1. 跨类型映射真的被套用（不再 skip）：关系改挂、计数累加、source 删除；
2. source 解析仍然严格按类型：同名异型的另一个实体不会被误当 source 合掉。

手动合并 API 的「类型不一致拒绝」（TYPE_MISMATCH）是另一层的防呆，保持不变 ——
批量映射表代表人工确认过的意图，可以放宽；单次点击操作要拦。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.domain import GraphEntity, GraphMergeMapping, GraphRelation
from app.services.domain.graph import apply_merge_mappings


def _entity(db, *, entity_type: str, name: str, mention: int = 1) -> GraphEntity:
    entity = GraphEntity(
        id=uuid.uuid4(),
        entity_type=entity_type,
        canonical_name=name,
        normalized_name=name.lower(),
        display_name=name,
        attributes={},
        mention_count=mention,
        document_count=1,
    )
    db.add(entity)
    return entity


def _mapping(db, *, entity_type: str, source_name: str, target_name: str) -> None:
    db.add(
        GraphMergeMapping(
            id=uuid.uuid4(),
            entity_type=entity_type,
            source_display_name=source_name,
            source_normalized_name=source_name.lower(),
            target_display_name=target_name,
            target_normalized_name=target_name.lower(),
            note="测试映射",
        )
    )


def _relation(db, *, subject: GraphEntity, predicate: str, object_: GraphEntity) -> None:
    db.add(
        GraphRelation(
            id=uuid.uuid4(),
            subject_id=subject.id,
            predicate=predicate,
            object_id=object_.id,
            confidence=0.9,
            support_count=1,
            evidence=[],
            locked=False,
        )
    )


def test_cross_type_mapping_is_applied(db):
    """跨类型映射：parameter_value 并入 material，关系改挂、source 删除。"""
    source = _entity(db, entity_type="parameter_value", name="粉末材料 AlSi10Mg", mention=3)
    target = _entity(db, entity_type="material", name="AlSi10Mg（人工材料）", mention=5)
    defect = _entity(db, entity_type="defect", name="气孔")
    db.flush()

    _relation(db, subject=source, predicate="exhibits_defect", object_=defect)

    _mapping(
        db,
        entity_type="parameter_value",
        source_name="粉末材料 AlSi10Mg",
        target_name="AlSi10Mg（人工材料）",
    )
    db.commit()

    stats = apply_merge_mappings(db)

    assert stats["applied"] == 1, f"跨类型映射应被套用，实际 {stats}"
    assert stats["skipped"] == 0

    remaining_ids = {row.id for row in db.scalars(select(GraphEntity)).all()}
    assert source.id not in remaining_ids, "source 应被删除"
    assert target.id in remaining_ids
    assert target.mention_count == 8, "mention_count 应累加（3 + 5）"
    assert target.locked is True

    edges = {
        (row.subject_id, row.predicate, row.object_id)
        for row in db.scalars(select(GraphRelation)).all()
    }
    assert (target.id, "exhibits_defect", defect.id) in edges, "关系应改挂到 target"


def test_same_name_other_type_is_not_touched(db):
    """同名异型守卫：映射只合并记录类型的 source，不误挂其他类型的同名实体。"""
    pv = _entity(db, entity_type="parameter_value", name="激光功率", mention=2)
    material_same_name = _entity(db, entity_type="material", name="激光功率", mention=9)
    target = _entity(db, entity_type="material", name="激光功率（人工规范）", mention=4)
    db.flush()

    _mapping(
        db,
        entity_type="parameter_value",
        source_name="激光功率",
        target_name="激光功率（人工规范）",
    )
    db.commit()

    stats = apply_merge_mappings(db)

    assert stats["applied"] == 1
    remaining_ids = {row.id for row in db.scalars(select(GraphEntity)).all()}
    assert pv.id not in remaining_ids, "记录类型的 source 应被并掉"
    assert material_same_name.id in remaining_ids, "同名异型的 material 实体不应被误挂"
    assert target.id in remaining_ids
    assert target.mention_count == 6, "只累加 parameter_value 侧（2 + 4）"
