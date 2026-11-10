"""把科研 Idea 转成实验方案草稿（C-3）。

## 为什么是"草稿"而不是"方案"

`ideas` 与 `experiment_plans` 是两套独立数据：

- Idea 是自然语言（问题 / 方法 / 创新点 / 资源 / 风险）；
- 实验方案是结构化参数组合（材料 + 目标性能 + 若干参数组 + 文献证据 + 置信度）。

把前者转成后者时，唯一无法自动生成的是 `combinations`——那是"在什么参数区间里试"
的具体数值，必须由懂工艺的人定，或者由领域图谱的参数影响聚合推出来。
硬编一组参数冒充"系统推荐"是不可接受的，所以这里**留空并明确告知**。

## 转换的是"上下文"，不是"结论"

本模块做的是把 Idea 里已有的信息搬运到方案里：
- `related_docs` → `evidence`（保留 chunk 锚点，仍可回溯原文）
- 方法 / 资源 / 风险 → `caveats`（执行时最该被提醒的三件事）
- 标题 + 创新点 → 方案的备注

并返回 `missing` 列表，告诉调用方还差什么才能成为可执行方案。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.domain import ExperimentPlan
from app.models.idea import Idea
from app.models.user import User

logger = logging.getLogger(__name__)

# 目标性能方向：与领域模块的既有取值保持一致
_DIRECTIONS = {"higher_better", "lower_better", "target_value"}


def plan_from_idea(
    db: Session,
    *,
    user: User,
    idea_id,
    target_property: str,
    material: str | None = None,
    target_value: float | None = None,
    target_direction: str = "higher_better",
) -> tuple[ExperimentPlan, list[str]]:
    """由 Idea 生成实验方案草稿，返回 (方案, 缺失项列表)。

    只看得到自己的 Idea（Idea 是个人产出，不随文献可见性扩散）。
    """
    idea = db.get(Idea, idea_id)
    if idea is None or idea.owner_id != user.id:
        raise ApiError(404, "IDEA_NOT_FOUND", "Idea 不存在")

    property_name = (target_property or "").strip()
    if not property_name:
        raise ApiError(422, "TARGET_REQUIRED", "请指定要优化的目标性能（如「致密度」）")
    if target_direction not in _DIRECTIONS:
        raise ApiError(
            422, "INVALID_DIRECTION", f"目标方向必须是 {sorted(_DIRECTIONS)} 之一"
        )

    evidence = _to_evidence(idea.related_docs)
    caveats = _compose_caveats(idea)

    plan = ExperimentPlan(
        owner_id=user.id,
        material=(material or "").strip() or None,
        target_property=property_name[:64],
        target_value=target_value,
        target_direction=target_direction,
        # 参数组合留空：这是唯一不能自动生成的部分，编造即失去参考价值
        combinations=[],
        evidence=evidence,
        support_count=len(evidence),
        # 置信度按证据条数给一个保守初值，且不高于 Idea 自身的可行性分，
        # 避免"从 Idea 转过来反而更可信"的荒谬结论
        confidence=round(min(0.4, 0.1 * len(evidence)) * max(idea.score_feasibility, 0.5), 4),
        caveats=caveats,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)

    missing: list[str] = []
    if not plan.combinations:
        missing.append("参数组合：需在领域知识页按材料与目标性能补充至少一组工艺参数")
    if not plan.material:
        missing.append("材料：未指定材料，参数推荐会失去针对性")
    if not evidence:
        missing.append("文献证据：该 Idea 没有可追溯的相关文献，建议先补充引用")
    if target_value is None:
        missing.append("目标数值：未给出量化目标，验收时无法判定是否达成")

    logger.info(
        "由 Idea 生成方案草稿 idea=%s plan=%s evidence=%d missing=%d",
        idea.id,
        plan.id,
        len(evidence),
        len(missing),
    )
    return plan, missing


def _to_evidence(related_docs: Any) -> list[dict[str, Any]]:
    """把 Idea 的相关文献引用转成方案的 evidence 结构。

    只保留有锚点的条目：没有 chunk 锚点的"引用"无法回溯原文，放进方案里会给
    "有证据支撑"的错觉。
    """
    if not isinstance(related_docs, list):
        return []
    evidence: list[dict[str, Any]] = []
    for item in related_docs:
        if not isinstance(item, dict):
            continue
        chunk_id = item.get("chunk_id")
        if not chunk_id:
            continue
        evidence.append(
            {
                "document_id": item.get("document_id"),
                "document_title": item.get("document_title") or item.get("title"),
                "chunk_id": chunk_id,
                "chunk_index": item.get("chunk_index"),
                "snippet": item.get("snippet"),
                "origin": "idea",
            }
        )
    return evidence


def _compose_caveats(idea: Idea) -> str:
    """执行时最该被提醒的三件事：方法要点、资源前提、已知风险。"""
    blocks: list[str] = [f"来源：由 Idea「{idea.title}」转换生成（草稿，参数组合待补全）。"]
    if idea.method:
        blocks.append(f"方法要点：{idea.method.strip()[:600]}")
    if idea.resources:
        blocks.append(f"资源前提：{idea.resources.strip()[:400]}")
    if idea.risks:
        blocks.append(f"已知风险：{idea.risks.strip()[:400]}")
    if idea.innovation:
        blocks.append(f"创新点：{idea.innovation.strip()[:300]}")
    return "\n".join(blocks)
