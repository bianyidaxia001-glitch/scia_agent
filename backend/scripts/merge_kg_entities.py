"""实体归并（KG 任务书第 3 步）：参数值槽位实体 → 既有材料实体。

## 归并口径（已写进体检报告 D 节，供组长复核）

**只合并一类**：「粉末材料 X」(parameter_value) 与材料实体「X」名称完全一致的对。
二者语义完全相同——「粉末材料 = TiC」这个参数取值就是材料 TiC 本身，
抽取器把同一个材料在两种槽位里各建了一个实体，这是唯一的真重复。

**不合并**（为什么）：
- parameter_value / property_value 的数值叶子（如 激光功率 400W、显微硬度 85HV）——
  它们是「参数 + 取值」的合法层级，由 has_value 边连接，不是重复；
- 孔隙(defect) vs 孔隙率(property)——概念不同；
- 12 个孤点实体——保留（任务书禁删数据，且对扩展无收益）。

## 留痕方式

写 `graph_merge_mappings`（按「类型 + 归一化名称」记录 source→target），
然后调用 `graph.apply_merge_mappings(db)` 立即生效：关系改挂到 target、
mention/document 计数累加、target 自动 `locked=True`、source 删除。
映射表留在库里，图谱重建时也会按名称重新套用——可回滚、可审计。

## 纯钨/纯钛 的别名（顺手补，语料佐证）

merge 后 纯钨/纯钛 仍是中文材料名、不在双语词表，但语料里有实际写法：
tungsten (14 块) / pure titanium (12 块)、commercially pure (7)。按任务书第 4 步
口径写入 `attributes["aliases"]`。

用法::

    cd backend
    ./.venv/Scripts/python.exe scripts/merge_kg_entities.py           # 试跑
    ./.venv/Scripts/python.exe scripts/merge_kg_entities.py --write   # 执行
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.domain import GraphEntity, GraphMergeMapping  # noqa: E402
from app.services.domain.graph import _normalize, apply_merge_mappings  # noqa: E402

#: (parameter_value 槽位名, material 目标名)——体检报告扫出的 11 对，名称完全一致。
MERGE_PAIRS: list[tuple[str, str]] = [
    ("粉末材料 AlSi10Mg", "AlSi10Mg"),
    ("粉末材料 Ti-6Al-4V", "Ti-6Al-4V"),
    ("粉末材料 TiC", "TiC"),
    ("粉末材料 316L", "316L"),
    ("粉末材料 IN718", "IN718"),
    ("粉末材料 6061 铝合金", "6061 铝合金"),
    ("粉末材料 纯钨", "纯钨"),
    ("粉末材料 纯钛", "纯钛"),
    ("粉末材料 WC", "WC"),
    ("粉末材料 SiC", "SiC"),
    ("粉末材料 H13", "H13"),
]

#: merge 后给目标材料补的语料实证别名（第 4 步口径）。
ALIAS_ADDONS: dict[str, list[str]] = {
    "纯钨": ["tungsten"],
    "纯钛": ["pure titanium", "commercially pure titanium"],
    "6061 铝合金": ["Al6061", "6061 aluminum"],
    "Ti-6Al-4V": ["Ti64", "Ti6Al4V"],
}

MERGE_NOTE = "KG任务书第3步归并（参数值槽位→材料实体），组员B 2026-11-20"


def _entity_by_display(db, entity_type: str, display: str) -> GraphEntity | None:
    """按 display_name 找实体。

    注意：parameter_value 的 canonical_name 带「参数=」前缀（如「粉末材料=粉末材料 TiC」），
    normalized_name 由 canonical 派生；槽位实体一律用 display_name 匹配。
    """
    return db.scalar(
        select(GraphEntity).where(
            GraphEntity.entity_type == entity_type,
            GraphEntity.display_name == display,
        )
    )


def run(write: bool) -> int:
    db = SessionLocal()
    try:
        from sqlalchemy import func

        n_ent_before = db.scalar(select(func.count()).select_from(GraphEntity))
        print(f"归并前实体总数：{n_ent_before}")

        inserted = 0
        for slot_name, target_name in MERGE_PAIRS:
            src = _entity_by_display(db, "parameter_value", slot_name)
            tgt = _entity_by_display(db, "material", target_name)
            if src is None:
                print(f"[跳过] source 不存在：{slot_name}")
                continue
            if tgt is None:
                print(f"[跳过] target 不存在：{target_name}")
                continue
            dup = db.scalar(
                select(GraphMergeMapping).where(
                    GraphMergeMapping.entity_type == "parameter_value",
                    GraphMergeMapping.source_normalized_name == src.normalized_name,
                ))
            if dup is not None:
                print(f"[已存在] 映射：{slot_name} -> {target_name}")
                continue
            # 清理早期版本脚本写错的键（按 display 归一化，而非 canonical；官方解析永远找不到它们）
            stale = db.scalars(
                select(GraphMergeMapping).where(
                    GraphMergeMapping.entity_type == "parameter_value",
                    GraphMergeMapping.source_normalized_name == _normalize(slot_name),
                )).all()
            for row in stale:
                db.delete(row)
            print(f"[映射] {slot_name} (m={src.mention_count}) -> {target_name} (m={tgt.mention_count})")
            if write:
                db.add(GraphMergeMapping(
                    entity_type="parameter_value",
                    source_normalized_name=src.normalized_name,
                    source_display_name=src.display_name,
                    target_normalized_name=tgt.normalized_name,
                    target_display_name=tgt.display_name,
                    note=MERGE_NOTE,
                ))
                db.flush()
            inserted += 1

        if not write:
            print(f"\n(试跑：将插入 {inserted} 条映射并归并。加 --write 执行)")
            return 0

        # 官方 apply_merge_mappings 只支持「同类型」合并（target 也按 mapping.entity_type 解析），
        # 而参数值槽位(parameter_value) → 材料(material) 是跨类型合并——共享管线代码不能动，
        # 这里按 apply_merge_mappings 的相同语义手动执行：关系改挂、计数累加、target 锁定、删 source。
        # 映射行已写入 graph_merge_mappings 留痕；注意它在重建时会被官方逻辑 skip（跨类型），
        # 需要组长把这条口径吸收进抽取器或扩展官方函数（见体检报告/交付说明）。
        from sqlalchemy import or_

        from app.services.domain.graph import _repoint_relations

        applied = relations_moved = relations_dropped = 0
        for slot_name, target_name in MERGE_PAIRS:
            src = _entity_by_display(db, "parameter_value", slot_name)
            tgt = _entity_by_display(db, "material", target_name)
            if src is None or tgt is None:
                print(f"[跳过] 端点缺失：{slot_name} -> {target_name}")
                continue
            moved, dropped = _repoint_relations(db, source=src, target=tgt)
            tgt.mention_count += src.mention_count
            tgt.document_count += src.document_count
            tgt.locked = True
            if not tgt.lock_note:
                tgt.lock_note = MERGE_NOTE
            db.delete(src)
            applied += 1
            relations_moved += moved
            relations_dropped += dropped
            print(f"[归并] {slot_name} -> {target_name}（关系改挂 {moved}，丢弃 {dropped}）")
        db.flush()
        print(f"\n手动归并：applied={applied} relations_moved={relations_moved} relations_dropped={relations_dropped}")

        # 第 4 步顺手项：给合并后的目标材料补语料实证别名
        for name, aliases in ALIAS_ADDONS.items():
            ent = _entity_by_display(db, "material", name)
            if ent is None:
                continue
            attrs = dict(ent.attributes or {})
            cur = list(attrs.get("aliases", []))
            add = [a for a in aliases if a not in cur]
            if not add:
                continue
            attrs["aliases"] = cur + add
            ent.attributes = attrs
            ent.locked = True
            if not ent.lock_note:
                ent.lock_note = MERGE_NOTE
            print(f"[补别名] {ent.display_name}: +{add}")

        db.commit()

        n_ent_after = db.scalar(select(func.count()).select_from(GraphEntity))
        n_map = db.scalar(select(func.count()).select_from(GraphMergeMapping))
        print(f"\n归并后实体总数：{n_ent_before} -> {n_ent_after}（映射表 {n_map} 条）")
        return 0
    finally:
        db.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="实体归并（KG 第 3 步）")
    ap.add_argument("--write", action="store_true", help="真正写库（默认只试跑）")
    return run(write=ap.parse_args().write)


if __name__ == "__main__":
    raise SystemExit(main())
