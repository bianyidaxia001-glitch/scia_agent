"""管理员人工干预与回滚（FR4.4）。

需求原文要求四类干预：修正标签、重建索引、重训模型、（迭代）回滚。

一期如实实现为：
- **修正标签**：改文档 / Idea 的标签（同时维护 `tags_text` 检索键），前后快照可回滚；
- **重建索引**：重跑分块（`chunking.build_chunks`）；分块重建是幂等操作，**不可「回滚」到旧分块**，
  因此该干预显式标记 `reversible=False` 并说明原因，而不是假装能回滚；
- **重训模型**：一期不训练新模型。落地为两件真实可验证的事——
  ① 导出「上下文 + 结论 + 原因」反馈样本（供二期真实微调）；
  ② **按反馈再校准 Idea 四维评分权重**（写入运行时覆盖，可回滚），这是规则模型下真实生效的「再训练」；
- **回滚**：仅对可回滚干预生效，恢复快照并留痕。

所有干预都写 `Intervention`（before/after 快照）与审计日志。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.audit import AuditAction
from app.models.feedback import Intervention, InterventionAction, IterationComponent
from app.models.idea import Idea
from app.models.user import User, utcnow
from app.services import chunking, library, overrides
from app.services import feedback as feedback_service
from app.services import ideas as ideas_service
from app.services.audit import record_audit
from app.services.iteration import record_iteration
from app.services.metadata.dedup import normalize_tags, tags_to_text

logger = logging.getLogger(__name__)

WEIGHT_KEY = overrides.IDEA_WEIGHTS_KEY
# 再校准后的权重下限，避免某一维度被压到 0 导致评分退化为单一维度
MIN_WEIGHT = 0.05
TAG_TARGETS = {"document", "idea"}


def _document(db: Session, actor: User, document_id: uuid.UUID):
    return library.get_modifiable(db, actor, document_id)


def apply_tag_fix(
    db: Session,
    *,
    actor: User,
    target_type: str,
    target_id: uuid.UUID,
    add_tags: list[str] | None = None,
    remove_tags: list[str] | None = None,
    reason: str | None = None,
    request: Request | None = None,
) -> Intervention:
    """修正标签（FR4.4）。"""
    if target_type not in TAG_TARGETS:
        raise ApiError(422, "INVALID_TARGET_TYPE", "标签修正仅支持 document / idea")
    if not add_tags and not remove_tags:
        raise ApiError(422, "NOTHING_TO_UPDATE", "请提供要新增或移除的标签")

    to_add = normalize_tags([str(item) for item in (add_tags or [])])
    to_remove = {item.lower() for item in normalize_tags([str(item) for item in (remove_tags or [])])}

    if target_type == "document":
        target = _document(db, actor, target_id)
        before_tags = list(target.tags or [])
        merged = [item for item in before_tags if item.lower() not in to_remove]
        for item in to_add:
            if item.lower() not in {value.lower() for value in merged}:
                merged.append(item)
        target.tags = merged
        target.tags_text = tags_to_text(merged)
        target_title = target.title
    else:
        target = db.get(Idea, target_id)
        if target is None or not ideas_service.can_modify(actor, target):
            raise ApiError(404, "TARGET_NOT_FOUND", "Idea 不存在或您无权操作")
        before_tags = list(target.tags or [])
        merged = [item for item in before_tags if item.lower() not in to_remove]
        for item in to_add:
            if item.lower() not in {value.lower() for value in merged}:
                merged.append(item)
        target.tags = merged
        target.tags_text = tags_to_text(merged)
        target_title = target.title

    db.commit()

    intervention = Intervention(
        actor_id=actor.id,
        action=InterventionAction.fix_tags.value,
        target_type=target_type,
        target_id=target_id,
        before={"tags": before_tags, "title": target_title},
        after={"tags": merged, "title": target_title},
        reason=reason or "人工修正标签",
        reversible=True,
    )
    db.add(intervention)
    db.commit()
    db.refresh(intervention)

    record_audit(
        db,
        action=AuditAction.intervention_apply,
        actor=actor,
        target_type=target_type,
        target_id=target_id,
        detail={"action": "fix_tags", "added": to_add, "removed": sorted(to_remove)},
        request=request,
    )
    return intervention


def rebuild_index(
    db: Session,
    *,
    actor: User,
    document_id: uuid.UUID,
    reason: str | None = None,
    request: Request | None = None,
) -> tuple[Intervention, int]:
    """重建文献分块（FR4.4）。分块重建是幂等操作，故标记为不可回滚。"""
    document = _document(db, actor, document_id)
    before_count = len(chunking.list_chunks(db, document.id, limit=1000))
    after_count = chunking.build_chunks(db, document)

    intervention = Intervention(
        actor_id=actor.id,
        action=InterventionAction.reindex.value,
        target_type="document",
        target_id=document.id,
        before={"chunks": before_count},
        after={"chunks": after_count},
        reason=reason or "管理员重建索引",
        reversible=False,
    )
    db.add(intervention)
    db.commit()
    db.refresh(intervention)

    record_audit(
        db,
        action=AuditAction.intervention_apply,
        actor=actor,
        target_type="document",
        target_id=document.id,
        detail={
            "action": "reindex",
            "chunks_before": before_count,
            "chunks_after": after_count,
            "note": "分块重建幂等，不支持回滚",
        },
        request=request,
    )
    return intervention, after_count


def export_samples(
    db: Session,
    *,
    actor: User,
    component: str | None = None,
    limit: int = 500,
    request: Request | None = None,
) -> tuple[Intervention, list[dict[str, Any]]]:
    """导出反馈样本（FR4.4「重训」的样本侧）。不生成任何伪造的模型指标。"""
    samples = feedback_service.export_training_samples(db, component=component, limit=limit)
    if not samples:
        raise ApiError(409, "NO_FEEDBACK_SAMPLES", "暂无可导出的反馈样本（请先收集反馈）")

    intervention = Intervention(
        actor_id=actor.id,
        action=InterventionAction.export_samples.value,
        target_type="feedback",
        target_id=None,
        before={},
        after={"samples": len(samples), "component": component},
        reason="导出反馈样本供二期微调",
        reversible=False,
    )
    db.add(intervention)
    db.commit()
    db.refresh(intervention)

    record_audit(
        db,
        action=AuditAction.intervention_apply,
        actor=actor,
        target_type="feedback",
        detail={"action": "export_samples", "samples": len(samples), "component": component},
        request=request,
    )
    return intervention, samples


def _dimension_weights(samples: list[tuple[dict[str, float], str]]) -> tuple[list[float], dict[str, Any]]:
    """按「正/负反馈在各维度的均值差」再校准权重。

    samples：[(四维分字典, verdict)]。差值为正说明该维度区分度好，应获得更高权重。
    """
    dimensions = ["novelty", "feasibility", "impact", "compliance"]
    positive = [item for item, verdict in samples if verdict == "useful"]
    negative = [item for item, verdict in samples if verdict != "useful"]

    if not positive or not negative:
        raise ApiError(
            409,
            "INSUFFICIENT_FEEDBACK",
            "再校准需要同时存在正反馈与负反馈样本，当前样本不足以计算区分度",
        )

    raw: dict[str, float] = {}
    stats: dict[str, Any] = {"positive": len(positive), "negative": len(negative)}
    for dimension in dimensions:
        pos_mean = sum(item.get(dimension, 0.0) for item in positive) / len(positive)
        neg_mean = sum(item.get(dimension, 0.0) for item in negative) / len(negative)
        delta = round(pos_mean - neg_mean, 4)
        raw[dimension] = max(MIN_WEIGHT, delta)
        stats[dimension] = {"positive_mean": round(pos_mean, 4), "negative_mean": round(neg_mean, 4), "delta": delta}

    total = sum(raw.values())
    weights = [round(raw[name] / total, 4) for name in dimensions]
    # 四舍五入后微调最后一项，保证和为 1
    weights[-1] = round(1.0 - sum(weights[:-1]), 4)
    stats["raw"] = raw
    return weights, stats


def recalibrate_idea_weights(
    db: Session,
    *,
    actor: User,
    reason: str | None = None,
    request: Request | None = None,
) -> Intervention:
    """按反馈再校准 Idea 四维评分权重并立即生效（可回滚）。"""
    rows = db.scalars(
        select(Idea).where(Idea.score_reason.is_not(None))
    ).all()
    feedbacks = {
        (item.target_type, item.target_id): item.verdict
        for item in feedback_service.list_feedback(
            db, user=actor, target_type="idea", page=1, page_size=1000
        )[1]
    }
    if not feedbacks:
        raise ApiError(409, "NO_FEEDBACK_SAMPLES", "暂无 Idea 反馈，无法再校准权重")

    samples: list[tuple[dict[str, float], str]] = []
    for idea in rows:
        verdict = feedbacks.get(("idea", idea.id))
        if verdict is None:
            continue
        samples.append(
            (
                {
                    "novelty": idea.score_novelty,
                    "feasibility": idea.score_feasibility,
                    "impact": idea.score_impact,
                    "compliance": idea.score_compliance,
                },
                verdict,
            )
        )

    weights, stats = _dimension_weights(samples)
    previous = overrides.get_value(db, WEIGHT_KEY)
    previous, applied = overrides.set_value(db, key=WEIGHT_KEY, value=weights, actor_id=actor.id)

    intervention = Intervention(
        actor_id=actor.id,
        action=InterventionAction.recalibrate.value,
        target_type="idea_scoring",
        target_id=None,
        # `weights` 保存「原有覆盖值」（可能为 None，表示此前用环境变量默认）——
        # 回滚时据此删除覆盖而不是把默认值固化下来
        before={
            "weights": previous,
            "effective_weights_before": previous or list(get_settings().idea_weights),
        },
        after={"weights": applied, "stats": stats, "samples": len(samples)},
        reason=reason or "按反馈再校准评分权重",
        reversible=True,
    )
    db.add(intervention)
    db.commit()
    db.refresh(intervention)

    record_iteration(
        db,
        actor=actor,
        component=IterationComponent.scoring.value,
        version_from=str(previous or list(get_settings().idea_weights)),
        version_to=str(applied),
        change_summary="按反馈样本再校准 Idea 四维评分权重",
        evidence={
            "samples": len(samples),
            "dimension_stats": stats,
            "intervention_id": str(intervention.id),
        },
        request=request,
    )
    record_audit(
        db,
        action=AuditAction.intervention_apply,
        actor=actor,
        target_type="idea_scoring",
        detail={"action": "recalibrate", "weights": applied, "samples": len(samples)},
        request=request,
    )
    return intervention


def revert_intervention(
    db: Session,
    *,
    actor: User,
    intervention: Intervention,
    reason: str | None = None,
    request: Request | None = None,
) -> Intervention:
    """回滚一条可回滚的干预。"""
    if not intervention.reversible:
        raise ApiError(409, "NOT_REVERSIBLE", "该干预不支持回滚（如分块重建为幂等操作）")
    if intervention.reverted_at is not None:
        raise ApiError(409, "ALREADY_REVERTED", "该干预已回滚")

    action = intervention.action
    if action == InterventionAction.fix_tags.value:
        tags = list((intervention.before or {}).get("tags") or [])
        if intervention.target_type == "document" and intervention.target_id is not None:
            document = _document(db, actor, intervention.target_id)
            document.tags = tags
            document.tags_text = tags_to_text(tags)
        elif intervention.target_type == "idea" and intervention.target_id is not None:
            idea = db.get(Idea, intervention.target_id)
            if idea is None:
                raise ApiError(404, "TARGET_NOT_FOUND", "目标 Idea 已不存在")
            idea.tags = tags
            idea.tags_text = tags_to_text(tags)
        db.commit()
    elif action == InterventionAction.recalibrate.value:
        previous = (intervention.before or {}).get("weights")
        overrides.restore_value(
            db,
            key=WEIGHT_KEY,
            previous=None if previous is None else list(previous),
            actor_id=actor.id,
        )
        record_iteration(
            db,
            actor=actor,
            component=IterationComponent.scoring.value,
            version_from=str((intervention.after or {}).get("weights")),
            version_to=str(previous),
            change_summary="回滚评分权重再校准",
            evidence={"intervention_id": str(intervention.id)},
            request=request,
        )
    else:
        raise ApiError(422, "UNSUPPORTED_REVERT", f"暂不支持回滚动作 {action}")

    revert_record = Intervention(
        actor_id=actor.id,
        action=InterventionAction.revert.value,
        target_type=intervention.target_type,
        target_id=intervention.target_id,
        before=dict(intervention.after or {}),
        after=dict(intervention.before or {}),
        reason=reason or f"回滚干预 {action}",
        reversible=False,
    )
    db.add(revert_record)
    intervention.reverted_at = utcnow()
    db.commit()
    db.refresh(revert_record)

    record_audit(
        db,
        action=AuditAction.intervention_revert,
        actor=actor,
        target_type=intervention.target_type,
        target_id=intervention.target_id,
        detail={"action": action, "intervention_id": str(intervention.id)},
        request=request,
    )
    return revert_record


def list_interventions(
    db: Session, *, action: str | None = None, include_reverted: bool = True, limit: int = 100
) -> list[Intervention]:
    """干预记录列表。"""
    statement = select(Intervention)
    if action:
        statement = statement.where(Intervention.action == action)
    if not include_reverted:
        statement = statement.where(Intervention.reverted_at.is_(None))
    return list(db.scalars(statement.order_by(Intervention.created_at.desc()).limit(limit)).all())


__all__ = [
    "apply_tag_fix",
    "export_samples",
    "list_interventions",
    "rebuild_index",
    "recalibrate_idea_weights",
    "revert_intervention",
]
