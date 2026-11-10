"""迭代管理与 A/B 实验（FR4.3）。

原则：
- **结论可复算**：变体指标由「分流记录 + 反馈记录」重新计算得出，不落「手填指标」；
- **分流稳定**：采用 `hash(experiment_id:user_id)` 的确定性分流，同一用户在实验内始终命中同一变体，
  既不依赖随机数（可复现），也不需要额外的状态机；
- **采纳有门槛**：相对对照组提升达到 `min_improvement`（默认 10%）才给出「推荐采纳」结论；
  提升未达标或样本不足时明确说明原因，不给出伪结论；
- **落地才叫迭代**：采纳会写入 `IterationLog` 并（若变体配置了 override）真正修改运行时配置，
  同时留下可回滚的 `Intervention` 快照——只写日志不改变行为的迭代视为空转。
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.audit import AuditAction
from app.models.feedback import (
    ABAssignment,
    ABExperiment,
    ABVariant,
    ExperimentStatus,
    FeedbackItem,
    FeedbackVerdict,
    Intervention,
    InterventionAction,
    IterationComponent,
    IterationLog,
)
from app.models.user import User, utcnow
from app.services import overrides
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

# 统计上「够用」的最小样本量（仅用于给出提示，不作为硬门槛）
MIN_SAMPLE_SIZE = 20
VALID_COMPONENTS = {item.value for item in IterationComponent}


def _validate_component(component: str) -> str:
    if component not in VALID_COMPONENTS:
        raise ApiError(
            422,
            "INVALID_COMPONENT",
            f"不支持的组件 {component}；可选：" + "、".join(sorted(VALID_COMPONENTS)),
        )
    return component


# --------------------------------------------------------------------------------------
# 迭代日志
# --------------------------------------------------------------------------------------


def record_iteration(
    db: Session,
    *,
    actor: User | None,
    component: str,
    change_summary: str,
    version_from: str | None = None,
    version_to: str | None = None,
    evidence: dict[str, Any] | None = None,
    experiment_id: uuid.UUID | None = None,
    request: Request | None = None,
) -> IterationLog:
    """记录一次迭代（FR4.3）。"""
    entry = IterationLog(
        component=_validate_component(component),
        version_from=version_from,
        version_to=version_to,
        change_summary=change_summary,
        evidence=dict(evidence or {}),
        experiment_id=experiment_id,
        actor_id=actor.id if actor else None,
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)

    record_audit(
        db,
        action=AuditAction.iteration_record,
        actor=actor,
        target_type="iteration",
        target_id=entry.id,
        detail={
            "component": entry.component,
            "version_from": version_from,
            "version_to": version_to,
            "experiment_id": str(experiment_id) if experiment_id else None,
        },
        request=request,
    )
    return entry


def list_iterations(db: Session, *, component: str | None = None, limit: int = 50) -> list[IterationLog]:
    """读取迭代日志（默认按时间倒序）。"""
    statement = select(IterationLog)
    if component:
        statement = statement.where(IterationLog.component == component)
    return list(db.scalars(statement.order_by(IterationLog.created_at.desc()).limit(limit)).all())


# --------------------------------------------------------------------------------------
# A/B 实验
# --------------------------------------------------------------------------------------


def create_experiment(
    db: Session,
    *,
    actor: User,
    name: str,
    component: str,
    variants: list[dict[str, Any]],
    metric: str = "useful_rate",
    min_improvement: float = 0.10,
    notes: str | None = None,
    request: Request | None = None,
) -> tuple[ABExperiment, list[ABVariant]]:
    """创建实验（至少 2 个变体，且必须且仅有一个对照组）。"""
    component = _validate_component(component)
    if len(variants) < 2:
        raise ApiError(422, "TOO_FEW_VARIANTS", "A/B 实验至少需要 2 个变体（含对照组）")
    if not 0.0 <= min_improvement <= 1.0:
        raise ApiError(422, "INVALID_MIN_IMPROVEMENT", "min_improvement 必须在 0—1 之间")

    names = [str(item.get("name") or "").strip() for item in variants]
    if any(not item for item in names) or len(set(names)) != len(names):
        raise ApiError(422, "INVALID_VARIANT_NAME", "变体名称不能为空且不可重复")

    control_flags = [bool(item.get("is_control")) for item in variants]
    if sum(control_flags) > 1:
        raise ApiError(422, "TOO_MANY_CONTROLS", "只能指定一个对照组")
    if sum(control_flags) == 0:
        control_flags[0] = True

    experiment = ABExperiment(
        name=name.strip(),
        component=component,
        metric=metric,
        min_improvement=min_improvement,
        status=ExperimentStatus.draft.value,
        notes=notes,
        created_by=actor.id,
    )
    db.add(experiment)
    db.flush()

    created: list[ABVariant] = []
    for index, item in enumerate(variants):
        weight = float(item.get("weight", 1.0))
        if weight <= 0:
            raise ApiError(422, "INVALID_VARIANT_WEIGHT", "变体权重必须为正数")
        variant = ABVariant(
            experiment_id=experiment.id,
            name=names[index],
            is_control=control_flags[index],
            weight=weight,
            config=dict(item.get("config") or {}),
        )
        db.add(variant)
        created.append(variant)

    db.commit()
    db.refresh(experiment)
    for variant in created:
        db.refresh(variant)

    record_audit(
        db,
        action=AuditAction.experiment_create,
        actor=actor,
        target_type="experiment",
        target_id=experiment.id,
        detail={"name": experiment.name, "component": component, "variants": names},
        request=request,
    )
    return experiment, created


def get_experiment(db: Session, experiment_id: uuid.UUID) -> tuple[ABExperiment, list[ABVariant]]:
    """读取实验与变体，不存在则 404。"""
    experiment = db.get(ABExperiment, experiment_id)
    if experiment is None:
        raise ApiError(404, "EXPERIMENT_NOT_FOUND", "实验不存在")
    variants = list(
        db.scalars(
            select(ABVariant)
            .where(ABVariant.experiment_id == experiment.id)
            .order_by(ABVariant.created_at)
        ).all()
    )
    return experiment, variants


def list_experiments(db: Session, *, status: str | None = None, limit: int = 50) -> list[ABExperiment]:
    """实验列表。"""
    statement = select(ABExperiment)
    if status:
        statement = statement.where(ABExperiment.status == status)
    return list(db.scalars(statement.order_by(ABExperiment.created_at.desc()).limit(limit)).all())


def start_experiment(
    db: Session, *, actor: User, experiment: ABExperiment, request: Request | None = None
) -> ABExperiment:
    """开始实验（仅 draft 可开始）。"""
    if experiment.status != ExperimentStatus.draft.value:
        raise ApiError(409, "INVALID_EXPERIMENT_STATUS", "只有草稿状态的实验可以开始")
    experiment.status = ExperimentStatus.running.value
    experiment.started_at = utcnow()
    db.commit()
    db.refresh(experiment)

    record_audit(
        db,
        action=AuditAction.experiment_start,
        actor=actor,
        target_type="experiment",
        target_id=experiment.id,
        detail={"name": experiment.name},
        request=request,
    )
    return experiment


def assign_variant(
    db: Session, *, experiment: ABExperiment, variants: list[ABVariant], user: User
) -> ABAssignment:
    """为用户分配变体（确定性哈希，同一用户稳定命中同一变体）。"""
    existing = db.scalar(
        select(ABAssignment).where(
            ABAssignment.experiment_id == experiment.id,
            ABAssignment.user_id == user.id,
        )
    )
    if existing is not None:
        return existing

    if not variants:
        raise ApiError(409, "NO_VARIANTS", "实验没有可用变体")

    total_weight = sum(item.weight for item in variants)
    digest = hashlib.sha256(f"{experiment.id}:{user.id}".encode()).hexdigest()
    point = (int(digest[:12], 16) / float(0xFFFFFFFFFFFF)) * total_weight

    cumulative = 0.0
    chosen = variants[-1]
    for variant in variants:
        cumulative += variant.weight
        if point < cumulative:
            chosen = variant
            break

    assignment = ABAssignment(
        experiment_id=experiment.id, variant_id=chosen.id, user_id=user.id
    )
    db.add(assignment)
    db.commit()
    db.refresh(assignment)
    return assignment


def variant_for_user(
    db: Session, *, experiment: ABExperiment, user: User
) -> ABVariant | None:
    """读取用户已分配的变体（未分流返回 None）。"""
    assignment = db.scalar(
        select(ABAssignment).where(
            ABAssignment.experiment_id == experiment.id,
            ABAssignment.user_id == user.id,
        )
    )
    if assignment is None:
        return None
    return db.get(ABVariant, assignment.variant_id)


@dataclass(slots=True)
class VariantMetric:
    """单个变体的指标。"""

    variant_id: uuid.UUID
    name: str
    is_control: bool
    sample_size: int
    useful: int
    metric_value: float | None
    improvement: float | None = None
    sufficient_sample: bool = False


@dataclass(slots=True)
class ExperimentEvaluation:
    """实验结论（可复算）。"""

    experiment_id: uuid.UUID
    component: str
    metric: str
    min_improvement: float
    variants: list[VariantMetric]
    recommended_variant_id: uuid.UUID | None
    adopt_recommended: bool
    reason: str
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """转为可序列化结构（供接口返回与迭代日志留证）。"""
        return {
            "experiment_id": str(self.experiment_id),
            "component": self.component,
            "metric": self.metric,
            "min_improvement": self.min_improvement,
            "variants": [
                {
                    "variant_id": str(item.variant_id),
                    "name": item.name,
                    "is_control": item.is_control,
                    "sample_size": item.sample_size,
                    "useful": item.useful,
                    "metric_value": item.metric_value,
                    "improvement": item.improvement,
                    "sufficient_sample": item.sufficient_sample,
                }
                for item in self.variants
            ],
            "recommended_variant_id": (
                str(self.recommended_variant_id) if self.recommended_variant_id else None
            ),
            "adopt_recommended": self.adopt_recommended,
            "reason": self.reason,
            "notes": list(self.notes),
        }


def evaluate_experiment(
    db: Session,
    *,
    actor: User,
    experiment: ABExperiment,
    persist: bool = True,
    request: Request | None = None,
) -> ExperimentEvaluation:
    """基于分流与反馈计算各变体指标，并给出是否推荐采纳的结论。"""
    _, variants = get_experiment(db, experiment.id)
    if not variants:
        raise ApiError(409, "NO_VARIANTS", "实验没有变体")

    metrics: list[VariantMetric] = []
    for variant in variants:
        user_ids = list(
            db.scalars(
                select(ABAssignment.user_id).where(ABAssignment.variant_id == variant.id)
            ).all()
        )
        sample_size = 0
        useful = 0
        if user_ids:
            conditions = [
                FeedbackItem.user_id.in_(user_ids),
                FeedbackItem.component == experiment.component,
            ]
            if experiment.started_at is not None:
                conditions.append(FeedbackItem.created_at >= experiment.started_at)
            rows = db.scalars(select(FeedbackItem).where(*conditions)).all()
            sample_size = len(rows)
            useful = sum(1 for row in rows if row.verdict == FeedbackVerdict.useful.value)

        metric_value = None if sample_size == 0 else round(useful / sample_size, 4)
        metrics.append(
            VariantMetric(
                variant_id=variant.id,
                name=variant.name,
                is_control=variant.is_control,
                sample_size=sample_size,
                useful=useful,
                metric_value=metric_value,
                sufficient_sample=sample_size >= MIN_SAMPLE_SIZE,
            )
        )

    control = next((item for item in metrics if item.is_control), None)
    if control is None:
        raise ApiError(409, "NO_CONTROL", "实验缺少对照组，无法比较")

    notes: list[str] = []
    if control.metric_value is None:
        notes.append("对照组暂无反馈样本，无法计算相对提升")
    elif control.sample_size < MIN_SAMPLE_SIZE:
        notes.append(f"对照组样本量 {control.sample_size} 小于 {MIN_SAMPLE_SIZE}，结论仅供参考")

    for item in metrics:
        if item.is_control or control.metric_value in (None, 0):
            continue
        item.improvement = round(
            ((item.metric_value or 0.0) - control.metric_value) / control.metric_value, 4
        )

    candidates = [item for item in metrics if not item.is_control and item.improvement is not None]
    recommended: VariantMetric | None = None
    if candidates:
        best = max(candidates, key=lambda item: item.improvement or 0.0)
        if (best.improvement or 0.0) >= experiment.min_improvement:
            recommended = best

    if not candidates:
        reason = "对照组指标不可用，无法判断提升"
    elif recommended is None:
        best_improvement = max((item.improvement or 0.0) for item in candidates)
        reason = (
            f"最优变体提升 {best_improvement * 100:.1f}%，低于采纳门槛 "
            f"{experiment.min_improvement * 100:.0f}%"
        )
    else:
        reason = (
            f"变体「{recommended.name}」提升 {(recommended.improvement or 0.0) * 100:.1f}%，"
            f"达到采纳门槛 {experiment.min_improvement * 100:.0f}%"
        )

    if recommended is not None and not recommended.sufficient_sample:
        notes.append(
            f"推荐变体样本量 {recommended.sample_size} 小于 {MIN_SAMPLE_SIZE}，建议继续观察后再采纳"
        )

    evaluation = ExperimentEvaluation(
        experiment_id=experiment.id,
        component=experiment.component,
        metric=experiment.metric,
        min_improvement=experiment.min_improvement,
        variants=metrics,
        recommended_variant_id=recommended.variant_id if recommended else None,
        adopt_recommended=recommended is not None,
        reason=reason,
        notes=notes,
    )

    if persist:
        for variant in variants:
            metric = next(item for item in metrics if item.variant_id == variant.id)
            variant.metric_value = metric.metric_value
            variant.sample_size = metric.sample_size
        experiment.status = ExperimentStatus.completed.value
        experiment.ended_at = utcnow()
        db.commit()

        record_audit(
            db,
            action=AuditAction.experiment_evaluate,
            actor=actor,
            target_type="experiment",
            target_id=experiment.id,
            detail=evaluation.as_dict(),
            request=request,
        )
    return evaluation


def adopt_variant(
    db: Session,
    *,
    actor: User,
    experiment: ABExperiment,
    variant: ABVariant,
    reason: str | None = None,
    request: Request | None = None,
) -> Intervention:
    """采纳某变体：写迭代日志、（可选）落地运行时配置，并留下可回滚快照。"""
    if experiment.status == ExperimentStatus.rolled_back.value:
        raise ApiError(409, "INVALID_EXPERIMENT_STATUS", "实验已回滚，不能采纳")
    _, variants = get_experiment(db, experiment.id)
    if variant.experiment_id != experiment.id:
        raise ApiError(422, "VARIANT_NOT_IN_EXPERIMENT", "该变体不属于此实验")

    evaluation = evaluate_experiment(db, actor=actor, experiment=experiment, persist=True)
    control = next((item for item in variants if item.is_control), None)
    if control is None:
        raise ApiError(409, "NO_CONTROL", "实验缺少对照组")

    target_metric = next(
        (item for item in evaluation.variants if item.variant_id == variant.id), None
    )
    control_metric = next(
        (item for item in evaluation.variants if item.variant_id == control.id), None
    )
    before: dict[str, Any] = {
        "variant": control.name,
        "config": dict(control.config or {}),
        "metric_value": control_metric.metric_value if control_metric else None,
        "experiment": experiment.name,
    }
    after: dict[str, Any] = {
        "variant": variant.name,
        "config": dict(variant.config or {}),
        "improvement": target_metric.improvement if target_metric else None,
        "metric_value": target_metric.metric_value if target_metric else None,
    }

    # 变体若声明了 override，则真正修改运行时配置（否则「采纳」只是记账）
    override = (variant.config or {}).get("override")
    if isinstance(override, dict) and "key" in override:
        key = str(override["key"])
        previous, applied = overrides.set_value(
            db, key=key, value=override.get("value"), actor_id=actor.id
        )
        before["override"] = {"key": key, "value": previous}
        after["override"] = {"key": key, "value": applied}

    intervention = Intervention(
        actor_id=actor.id,
        action=InterventionAction.adopt_variant.value,
        target_type="experiment",
        target_id=experiment.id,
        before=before,
        after=after,
        reason=reason or evaluation.reason,
        reversible=True,
    )
    db.add(intervention)

    experiment.status = ExperimentStatus.adopted.value
    experiment.adopted_variant_id = variant.id
    db.commit()
    db.refresh(intervention)

    record_iteration(
        db,
        actor=actor,
        component=experiment.component,
        version_from=str((control.config or {}).get("version") or control.name),
        version_to=str((variant.config or {}).get("version") or variant.name),
        change_summary=(
            f"A/B 实验「{experiment.name}」采纳变体「{variant.name}」"
            + (f"：{reason}" if reason else f"：{evaluation.reason}")
        ),
        evidence={
            "evaluation": evaluation.as_dict(),
            "intervention_id": str(intervention.id),
        },
        experiment_id=experiment.id,
        request=request,
    )
    record_audit(
        db,
        action=AuditAction.experiment_adopt,
        actor=actor,
        target_type="experiment",
        target_id=experiment.id,
        detail={"variant": variant.name, "override": after.get("override")},
        request=request,
    )
    return intervention


def rollback_experiment(
    db: Session,
    *,
    actor: User,
    experiment: ABExperiment,
    reason: str | None = None,
    request: Request | None = None,
) -> Intervention:
    """回滚已采纳的实验：恢复被覆盖的运行时配置，并留痕。"""
    if experiment.status != ExperimentStatus.adopted.value:
        raise ApiError(409, "INVALID_EXPERIMENT_STATUS", "只有已采纳的实验可以回滚")

    adopted = db.scalar(
        select(Intervention)
        .where(
            Intervention.target_type == "experiment",
            Intervention.target_id == experiment.id,
            Intervention.action == InterventionAction.adopt_variant.value,
        )
        .order_by(Intervention.created_at.desc())
    )
    if adopted is None:
        raise ApiError(409, "NO_ADOPTION_RECORD", "找不到采纳记录，无法回滚")

    restored: dict[str, Any] = {}
    override_before = (adopted.before or {}).get("override")
    if isinstance(override_before, dict) and "key" in override_before:
        overrides.restore_value(
            db,
            key=str(override_before["key"]),
            previous=override_before.get("value"),
            actor_id=actor.id,
        )
        restored = {"key": override_before["key"], "value": override_before.get("value")}

    intervention = Intervention(
        actor_id=actor.id,
        action=InterventionAction.rollback_variant.value,
        target_type="experiment",
        target_id=experiment.id,
        before=dict(adopted.after or {}),
        after=dict(adopted.before or {}),
        reason=reason or "回滚已采纳的实验",
        reversible=False,
    )
    db.add(intervention)

    experiment.status = ExperimentStatus.rolled_back.value
    experiment.adopted_variant_id = None
    db.commit()
    db.refresh(intervention)

    record_iteration(
        db,
        actor=actor,
        component=experiment.component,
        version_from=str((adopted.after or {}).get("variant") or ""),
        version_to=str((adopted.before or {}).get("variant") or ""),
        change_summary=f"A/B 实验「{experiment.name}」回滚"
        + (f"：{reason}" if reason else "：恢复对照组配置"),
        evidence={
            "restored_override": restored,
            "intervention_id": str(intervention.id),
            "rolled_back_from": str(adopted.id),
        },
        experiment_id=experiment.id,
        request=request,
    )
    record_audit(
        db,
        action=AuditAction.experiment_rollback,
        actor=actor,
        target_type="experiment",
        target_id=experiment.id,
        detail={"restored_override": restored},
        request=request,
    )
    return intervention


def experiment_overview(db: Session) -> dict[str, Any]:
    """实验总览（给管理端展示）。"""
    total = db.scalar(select(func.count()).select_from(ABExperiment)) or 0
    by_status: dict[str, int] = {}
    for row in db.scalars(select(ABExperiment)).all():
        by_status[row.status] = by_status.get(row.status, 0) + 1
    adopted = by_status.get(ExperimentStatus.adopted.value, 0)
    return {
        "total": total,
        "by_status": by_status,
        "adopted": adopted,
        "adoption_rate": None if total == 0 else round(adopted / total, 4),
    }
