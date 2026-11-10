"""FR5.4 实验设计辅助：按目标性能推荐参数组合。

方法（**文献证据聚合**，不是物理仿真）：
1. 从图谱中取出目标性能的**报告值实体**（如「致密度 99.5%」），按方向排序取最优的若干条；
2. 顺着每条性能值的证据（文献 + 分块 + 字符区间）回到原始分块，
   取出该分块中**同时出现的工艺参数取值**——这就是「文献里达到该性能时用的参数」；
3. 汇总为参数组合：每个参数给出文献中出现的取值范围与最常见取值，并统计支持条数；
4. 输出推荐组合 + 证据列表 + 置信度 + **明确的口径声明**（证据统计，非仿真；需人工评估可行性）。

诚实性约束：
- 证据不足（少于 `MIN_SUPPORT` 条）时**不出推荐**，而是返回 `INSUFFICIENT_EVIDENCE`；
- 置信度按「证据条数」与「参数覆盖度」计算并写入口径说明，不做夸大；
- 人工可行性评估结果单独存字段，便于按 FR5.4 的「可行性 ≥70%」口径统计（5 分制 ≥4 视为可行）。
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter, defaultdict
from typing import Any

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.audit import AuditAction
from app.models.domain import (
    EntityType,
    ExperimentPlan,
    GraphEntity,
    GraphRelation,
    PlanStatus,
    ProcessParameter,
    RelationPredicate,
)
from app.models.user import User, UserRole, utcnow
from app.services.audit import record_audit
from app.services.domain import ontology

logger = logging.getLogger(__name__)

MIN_SUPPORT = 1          # 至少 1 条文献证据才出推荐（不足则明确拒绝）
MAX_PROPERTY_VALUES = 12  # 参与聚合的最优性能值数量
FEASIBLE_SCORE = 4        # 5 分制：≥4 视为「可行」，用于 FR5.4 的可行性统计口径
CAVEAT_TEXT = (
    "本推荐基于文献证据统计（同分块共现），不是物理仿真结果；"
    "未建模设备差异、粉末批次与后处理影响，参数区间不等同于工艺窗口，"
    "请结合实际设备与试件做可行性评估。"
)


def _canonical_property(name: str) -> ontology.PropertySpec:
    spec = ontology.PROPERTY_INDEX.get(name.strip().lower())
    if spec is None:
        raise ApiError(
            422,
            "UNKNOWN_PROPERTY",
            f"本体中没有性能指标「{name}」；可选："
            + "、".join(item.canonical for item in ontology.PROPERTIES),
        )
    assert isinstance(spec, ontology.PropertySpec)
    return spec


def _canonical_material(name: str | None) -> str | None:
    if not name:
        return None
    spec = ontology.MATERIAL_INDEX.get(name.strip().lower())
    if spec is None:
        return name.strip()
    return getattr(spec, "canonical", name)


def _rank_property_values(
    db: Session, *, canonical: str, direction: str, limit: int
) -> list[tuple[GraphEntity, float]]:
    """取出目标性能的报告值实体并按方向排序（越高越好取大值）。"""
    prefix = f"{canonical}="
    rows = list(
        db.scalars(
            select(GraphEntity).where(
                GraphEntity.entity_type == EntityType.property_value.value,
                GraphEntity.normalized_name.like(f"{prefix.lower()}%"),
            )
        ).all()
    )
    scored: list[tuple[GraphEntity, float]] = []
    for entity in rows:
        value = entity.attributes.get("value")
        if value is None:
            continue
        scored.append((entity, float(value)))
    scored.sort(key=lambda item: item[1], reverse=direction == "higher_better")
    return scored[:limit]


def _chunk_evidence(
    db: Session, *, value_entity: GraphEntity
) -> list[dict[str, Any]]:
    """通过 reported_value 关系拿到该性能值的证据分块。"""
    relations = list(
        db.scalars(
            select(GraphRelation).where(
                GraphRelation.predicate == RelationPredicate.reported_value.value,
                GraphRelation.object_id == value_entity.id,
            )
        ).all()
    )
    evidence: list[dict[str, Any]] = []
    for relation in relations:
        for item in relation.evidence or []:
            if item.get("chunk_id"):
                evidence.append(item)
    return evidence


def _summarize_parameter_combination(
    rows: list[ProcessParameter], *, material: str | None
) -> list[dict[str, Any]]:
    """把同分块里的参数记录汇总成「每个参数一组取值」。"""
    buckets: dict[str, list[ProcessParameter]] = defaultdict(list)
    for row in rows:
        if material and material not in (row.materials or []):
            continue
        buckets[row.canonical].append(row)

    summary: list[dict[str, Any]] = []
    for canonical, items in buckets.items():
        values = [item for item in items if item.value_min is not None]
        labels = [
            item.text_value
            or (
                f"{_fmt(item.value_min)}—{_fmt(item.value_max)}"
                if item.value_max is not None and item.value_max > (item.value_min or 0)
                else f"{_fmt(item.value_min)}"
            )
            for item in items
            if item.value_min is not None or item.text_value
        ]
        if not labels:
            continue
        most_common, count = Counter(labels).most_common(1)[0]
        entry: dict[str, Any] = {
            "name": canonical,
            "unit": items[0].unit,
            "most_common": most_common,
            "support_count": count,
            "sample_count": len(labels),
        }
        if values:
            numeric = [item.value_min for item in values if item.value_min is not None]
            highs = [item.value_max or item.value_min for item in values if item.value_min is not None]
            entry["min"] = round(min(numeric), 4)  # type: ignore[arg-type]
            entry["max"] = round(max(highs), 4)    # type: ignore[arg-type]
            entry["recommended"] = (
                most_common
                if entry["min"] == entry["max"]
                else f"{_fmt(entry['min'])}—{_fmt(entry['max'])}"
            )
        summary.append(entry)

    summary.sort(key=lambda item: (-item["support_count"], item["name"]))
    return summary


def _fmt(value: float | None) -> str:
    if value is None:
        return "—"
    return str(int(value)) if abs(value - round(value)) < 1e-9 else f"{value:g}"


def recommend_parameters(
    db: Session,
    *,
    actor: User,
    target_property: str,
    target_value: float | None = None,
    material: str | None = None,
    max_values: int = MAX_PROPERTY_VALUES,
    request: Request | None = None,
) -> ExperimentPlan:
    """按目标性能推荐参数组合并落库（FR5.4）。"""
    spec = _canonical_property(target_property)
    material_canonical = _canonical_material(material)

    ranked = _rank_property_values(
        db, canonical=spec.canonical, direction=spec.direction, limit=max_values
    )
    if target_value is not None:
        ranked = [item for item in ranked if _meets_target(item[1], target_value, spec.direction)] or ranked

    if not ranked:
        raise ApiError(
            409,
            "INSUFFICIENT_EVIDENCE",
            f"知识图谱中尚无「{spec.canonical}」的报告值证据，请先构建图谱（或补充文献）后再试",
        )

    evidence: list[dict[str, Any]] = []
    chunk_ids: list[uuid.UUID] = []
    per_value_chunks: list[tuple[GraphEntity, list[uuid.UUID]]] = []
    for entity, value in ranked:
        value_chunks: list[uuid.UUID] = []
        for item in _chunk_evidence(db, value_entity=entity):
            chunk = uuid.UUID(str(item["chunk_id"]))
            value_chunks.append(chunk)
            chunk_ids.append(chunk)
            if len(evidence) < 8:
                evidence.append(
                    {
                        "property_value": entity.display_name,
                        "value": value,
                        "document_id": item.get("document_id"),
                        "document_title": item.get("document_title"),
                        "chunk_id": item.get("chunk_id"),
                        "char_start": item.get("char_start"),
                        "char_end": item.get("char_end"),
                        "snippet": item.get("snippet"),
                    }
                )
        per_value_chunks.append((entity, value_chunks))

    unique_chunks = list(dict.fromkeys(chunk_ids))
    if not unique_chunks:
        raise ApiError(409, "INSUFFICIENT_EVIDENCE", "性能值缺少可回溯的分块证据，无法给出推荐")

    rows = list(
        db.scalars(select(ProcessParameter).where(ProcessParameter.chunk_id.in_(unique_chunks))).all()
    )
    if len(unique_chunks) < MIN_SUPPORT or not rows:
        raise ApiError(
            409,
            "INSUFFICIENT_EVIDENCE",
            "与目标性能共现的工艺参数证据不足，请补充文献后重建图谱",
        )

    summary = _summarize_parameter_combination(rows, material=material_canonical)
    if not summary:
        raise ApiError(
            409,
            "INSUFFICIENT_EVIDENCE",
            "所选材料下没有可用的参数证据，请放宽材料条件或补充文献",
        )

    # 每个参数给出取值后，按「参数覆盖度 × 证据条数」给出置信度（口径写在 caveats 里）
    present = {row.canonical for row in rows}
    parameter_names = [item.canonical for item in ontology.PARAMETERS if item.canonical in present]
    coverage = len(summary) / max(1, len(parameter_names))
    best_value = ranked[0]
    combinations = [
        {
            "label": f"依据最优性能值 {best_value[0].display_name}",
            "source_property_value": best_value[0].display_name,
            "parameters": summary,
            "support_chunks": len(unique_chunks),
        }
    ]

    confidence = round(min(1.0, 0.4 + 0.4 * min(1.0, len(unique_chunks) / 5) + 0.2 * coverage), 4)
    plan = ExperimentPlan(
        owner_id=actor.id,
        material=material_canonical,
        target_property=spec.canonical,
        target_value=target_value,
        target_direction=spec.direction,
        combinations=combinations,
        evidence=evidence,
        support_count=len(unique_chunks),
        confidence=confidence,
        caveats=(
            f"{CAVEAT_TEXT} 置信度口径：0.4 + 0.4×min(1, 证据分块数/5) + 0.2×参数覆盖度"
            f"（当前证据分块 {len(unique_chunks)} 个，参数覆盖度 {coverage:.2f}）。"
        ),
        status=PlanStatus.draft.value,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)

    record_audit(
        db,
        action=AuditAction.plan_recommend,
        actor=actor,
        target_type="experiment_plan",
        target_id=plan.id,
        detail={
            "target_property": spec.canonical,
            "material": material_canonical,
            "support_chunks": len(unique_chunks),
            "parameters": [item["name"] for item in summary],
            "confidence": confidence,
        },
        request=request,
    )
    return plan


def _meets_target(value: float, target: float, direction: str) -> bool:
    """目标值筛选（越高越好取 ≥；越低越好取 ≤）。"""
    return value >= target if direction == "higher_better" else value <= target


def list_plans(
    db: Session, *, user: User, mine: bool = False, limit: int = 50
) -> list[ExperimentPlan]:
    """方案列表（普通用户仅本人；管理员可看全部）。"""
    statement = select(ExperimentPlan)
    if user.role != UserRole.admin.value or mine:
        statement = statement.where(ExperimentPlan.owner_id == user.id)
    return list(db.scalars(statement.order_by(ExperimentPlan.created_at.desc()).limit(limit)).all())


def get_plan(db: Session, *, user: User, plan_id: uuid.UUID) -> ExperimentPlan:
    """读取方案（越权按 404 处理）。"""
    plan = db.get(ExperimentPlan, plan_id)
    if plan is None or (user.role != UserRole.admin.value and plan.owner_id != user.id):
        raise ApiError(404, "PLAN_NOT_FOUND", "方案不存在或您无权访问")
    return plan


def evaluate_plan(
    db: Session,
    *,
    actor: User,
    plan: ExperimentPlan,
    feasibility_score: int,
    note: str | None = None,
    request: Request | None = None,
) -> ExperimentPlan:
    """记录人工可行性评估（FR5.4 验收口径：5 分制 ≥4 视为可行）。"""
    if not 1 <= feasibility_score <= 5:
        raise ApiError(422, "INVALID_SCORE", "可行性评分需在 1—5 之间")

    plan.feasibility_score = feasibility_score
    plan.evaluation_note = note
    plan.evaluated_by = actor.id
    plan.evaluated_at = utcnow()
    plan.status = PlanStatus.evaluated.value
    db.commit()
    db.refresh(plan)

    record_audit(
        db,
        action=AuditAction.plan_evaluate,
        actor=actor,
        target_type="experiment_plan",
        target_id=plan.id,
        detail={"feasibility_score": feasibility_score, "note": note},
        request=request,
    )
    return plan


def plan_evaluation_stats(db: Session) -> dict[str, Any]:
    """推荐方案的可行性达标率（FR5.4：≥70% 为达标）。"""
    plans = list(db.scalars(select(ExperimentPlan)).all())
    evaluated = [item for item in plans if item.feasibility_score is not None]
    feasible = [item for item in evaluated if (item.feasibility_score or 0) >= FEASIBLE_SCORE]
    return {
        "total": len(plans),
        "evaluated": len(evaluated),
        "feasible": len(feasible),
        "feasible_rate": None if not evaluated else round(len(feasible) / len(evaluated), 4),
        "target_rate": 0.70,
        "note": "5 分制中 ≥4 视为「可行」；达标判定需至少 10 份人工评估（见风险 R31）",
    }


__all__ = [
    "evaluate_plan",
    "get_plan",
    "list_plans",
    "plan_evaluation_stats",
    "recommend_parameters",
]
