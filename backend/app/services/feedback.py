"""闭环反馈与结构化偏好库（FR4.1 / FR4.2）。

设计要点：
- **统一入口**：Idea / 综述 / 简报 / 文献 / 检索命中五类产出物共用一套反馈模型，
  同一用户对同一目标只保留一条记录（幂等 upsert），因此「反馈覆盖率」可按目标逐条核验；
- **目标必须可见**：提交前解析目标并复用各模块既有的可见性判定（不另写一套规则，避免分叉）；
  不可见按 404 处理，不泄露存在性；
- **强制结构化**：原因标签与自由文本至少填其一（否则 422），落库即为结构化数据；
- **偏好库由反馈聚合**：正反馈沉淀「主题偏好」（标签/分类/主题），负反馈沉淀「原因偏好」，
  权重 = (正 − 负) / (正 + 负)，范围 [-1, 1]，可被后续反馈自然覆盖；
- **保留上下文**：每条反馈记录产出该目标时的提示词版本/模型/检索模式，供 FR4.3 归因与分桶。
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.audit import AuditAction
from app.models.brief import Brief
from app.models.document import Document
from app.models.feedback import (
    FeedbackItem,
    FeedbackTargetType,
    FeedbackVerdict,
    IterationComponent,
    Preference,
    PreferenceDimension,
)
from app.models.idea import Idea
from app.models.review import Review
from app.models.search import KeywordGroup, SearchHit
from app.models.user import User, UserRole
from app.services import ideas as ideas_service
from app.services import keyword_groups as keyword_groups_service
from app.services import library as library_service
from app.services.audit import record_audit
from app.services.metadata.dedup import normalize_tags

logger = logging.getLogger(__name__)

_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]{1,31}")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

# 目标类型 → 默认被迭代组件（可由请求中的 context.component 覆盖）
DEFAULT_COMPONENT: dict[str, str] = {
    FeedbackTargetType.idea.value: IterationComponent.prompt.value,
    FeedbackTargetType.review.value: IterationComponent.prompt.value,
    FeedbackTargetType.brief.value: IterationComponent.briefing.value,
    FeedbackTargetType.document.value: IterationComponent.retrieval.value,
    FeedbackTargetType.search_hit.value: IterationComponent.ranking.value,
}

POSITIVE_VERDICTS = {FeedbackVerdict.useful.value}
NEGATIVE_VERDICTS = {
    FeedbackVerdict.useless.value,
    FeedbackVerdict.infeasible.value,
    FeedbackVerdict.misunderstood.value,
    FeedbackVerdict.outdated.value,
    FeedbackVerdict.off_topic.value,
}
# 自由文本最多提取的候选词数量（避免偏好库被长文本淹没）
MAX_TEXT_TERMS = 5
MAX_REASON_TAGS = 10


def _polarity(verdict: str) -> int:
    """反馈极性：+1 正 / -1 负 / 0 中性。"""
    if verdict in POSITIVE_VERDICTS:
        return 1
    if verdict in NEGATIVE_VERDICTS:
        return -1
    return 0


def resolve_component(target_type: str, context: dict[str, Any] | None) -> str:
    """确定该反馈用于迭代哪个组件（显式指定优先，其次按目标类型默认）。"""
    explicit = (context or {}).get("component")
    if isinstance(explicit, str) and explicit in {item.value for item in IterationComponent}:
        return explicit
    return DEFAULT_COMPONENT.get(target_type, IterationComponent.prompt.value)


# --------------------------------------------------------------------------------------
# 目标解析（复用各模块既有可见性判定）
# --------------------------------------------------------------------------------------


def _target_meta(
    db: Session, user: User, target_type: str, target_id: uuid.UUID
) -> tuple[str | None, list[str], str | None, str | None]:
    """返回 (标题, 标签, 分类, 主题)；目标不可见/不存在一律 404。"""
    is_admin = user.role == UserRole.admin.value

    if target_type == FeedbackTargetType.idea.value:
        idea = db.get(Idea, target_id)
        if idea is None or not ideas_service.is_visible(user, idea):
            raise ApiError(404, "TARGET_NOT_FOUND", "Idea 不存在或您无权访问")
        return idea.title, list(idea.tags or []), idea.category, None

    if target_type == FeedbackTargetType.review.value:
        review = db.get(Review, target_id)
        if review is None or not (is_admin or review.owner_id == user.id):
            raise ApiError(404, "TARGET_NOT_FOUND", "综述不存在或您无权访问")
        return review.title, [], None, review.topic

    if target_type == FeedbackTargetType.brief.value:
        brief = db.get(Brief, target_id)
        if brief is None or not (is_admin or brief.owner_id == user.id):
            raise ApiError(404, "TARGET_NOT_FOUND", "简报不存在或您无权访问")
        return brief.title, [], None, None

    if target_type == FeedbackTargetType.document.value:
        document: Document = library_service.get_visible(db, user, target_id)
        return document.title, list(document.tags or []), None, None

    if target_type == FeedbackTargetType.search_hit.value:
        hit = db.get(SearchHit, target_id)
        if hit is None:
            raise ApiError(404, "TARGET_NOT_FOUND", "检索命中不存在")
        group = db.get(KeywordGroup, hit.group_id)
        if group is None or not (is_admin or keyword_groups_service.is_visible(user, group)):
            raise ApiError(404, "TARGET_NOT_FOUND", "检索命中不存在或您无权访问")
        return hit.title, [], None, None

    raise ApiError(
        422,
        "INVALID_TARGET_TYPE",
        f"不支持的反馈目标类型 {target_type}；可选："
        + "、".join(item.value for item in FeedbackTargetType),
    )


# --------------------------------------------------------------------------------------
# 偏好库聚合（FR4.2）
# --------------------------------------------------------------------------------------


def _comment_terms(comment: str | None) -> list[str]:
    """从自由文本中提取候选词。

    注意：检索用的是中文 bigram 分词（适合召回），但偏好库需要「成词」的条目，
    否则会出现「据不」这类碎片。因此这里按「整段中文词（2—6 字）+ 英文词（≥2 字符）」提取。
    """
    if not comment:
        return []
    terms: list[str] = []
    for match in _LATIN_WORD_RE.finditer(comment):
        term = match.group(0).lower()
        if len(term) >= 2 and term not in terms:
            terms.append(term)
    for run in _CJK_RUN_RE.findall(comment):
        if 2 <= len(run) <= 6 and run not in terms:
            terms.append(run)
    return terms[:MAX_TEXT_TERMS]


def _preference_terms(
    *,
    verdict: str,
    reason_tags: list[str],
    comment: str | None,
    tags: list[str],
    category: str | None,
    topic: str | None,
) -> dict[str, list[str]]:
    """按维度给出该反馈影响的偏好项。"""
    result: dict[str, list[str]] = {}
    polarity = _polarity(verdict)

    # 原因维度：原因标签始终进入；负向反馈的自由文本也归入原因（描述「哪里不行」）
    reason_values = list(reason_tags)
    if polarity < 0:
        reason_values.extend(_comment_terms(comment))
    reason_values = [item for item in dict.fromkeys(reason_values) if item]
    if reason_values:
        result[PreferenceDimension.reason.value] = reason_values

    # 主题维度：只有正反馈才视为「喜欢这个主题」的信号（负反馈不应反向表达「不喜欢该主题」）
    if polarity > 0:
        topic_values: list[str] = []
        topic_values.extend(tags)
        if category:
            topic_values.append(category)
        if topic:
            topic_values.append(topic)
        topic_values.extend(_comment_terms(comment))
        topic_values = [item for item in dict.fromkeys(topic_values) if item]
        if topic_values:
            result[PreferenceDimension.topic.value] = topic_values

    return result


def _apply_preference_delta(
    db: Session,
    *,
    user_id: uuid.UUID,
    dimension: str,
    value: str,
    polarity: int,
    reverse: bool = False,
    reason: str | None,
) -> None:
    """对某条偏好增量更新；权重 = (正 − 负) / (正 + 负)。

    `reverse=True` 时必须**真正撤销**原反馈的贡献（把对应的计数器减回去），
    否则修改反馈会让计数只增不减，偏好库会逐步失真。
    """
    row = db.scalar(
        select(Preference).where(
            Preference.user_id == user_id,
            Preference.dimension == dimension,
            Preference.value == value,
        )
    )
    if row is None:
        # 显式给初值：列的 default 只在 INSERT 时生效，新建对象上仍是 None
        row = Preference(
            user_id=user_id,
            dimension=dimension,
            value=value,
            weight=0.0,
            positive_count=0,
            negative_count=0,
        )
        db.add(row)

    step = -1 if reverse else 1
    if polarity > 0:
        row.positive_count = max(0, row.positive_count + step)
    elif polarity < 0:
        row.negative_count = max(0, row.negative_count + step)
    else:
        # 中性反馈只记录最近原因，不改变计数与权重
        row.last_reason = reason or row.last_reason
        db.flush()
        return

    total = row.positive_count + row.negative_count
    if total <= 0:
        # 正负计数都归零说明该偏好已无证据支持（例如反馈被修改/撤回）：
        # 直接删除，避免偏好库残留「零权重空条目」
        db.delete(row)
        db.flush()
        return
    row.weight = round((row.positive_count - row.negative_count) / total, 4)
    if reason:
        row.last_reason = reason[:512]
    db.flush()


def _adjust_preferences(
    db: Session,
    *,
    user_id: uuid.UUID,
    verdict: str,
    reason_tags: list[str],
    comment: str | None,
    tags: list[str],
    category: str | None,
    topic: str | None,
    reverse: bool = False,
) -> None:
    """写入或撤回一条反馈对偏好库的影响。"""
    polarity = _polarity(verdict)
    reason_text = (reason_tags[0] if reason_tags else None) or (comment or None)
    for dimension, values in _preference_terms(
        verdict=verdict,
        reason_tags=reason_tags,
        comment=comment,
        tags=tags,
        category=category,
        topic=topic,
    ).items():
        for value in values:
            _apply_preference_delta(
                db,
                user_id=user_id,
                dimension=dimension,
                value=value,
                polarity=polarity,
                reverse=reverse,
                reason=reason_text,
            )


def list_preferences(
    db: Session, *, user: User, dimension: str | None = None, limit: int = 100
) -> list[Preference]:
    """读取某用户的偏好库（按权重绝对值倒序）。"""
    statement = select(Preference).where(Preference.user_id == user.id)
    if dimension:
        statement = statement.where(Preference.dimension == dimension)
    rows = db.scalars(statement.limit(limit * 3)).all()
    rows = sorted(rows, key=lambda item: (-abs(item.weight), -item.updated_at.timestamp()))
    return list(rows[:limit])


def preference_summary(db: Session, *, user: User) -> dict[str, Any]:
    """偏好库概览：各维度条目数与正/负信号数。"""
    rows = db.scalars(select(Preference).where(Preference.user_id == user.id)).all()
    by_dimension: dict[str, int] = {}
    positive = 0
    negative = 0
    for row in rows:
        by_dimension[row.dimension] = by_dimension.get(row.dimension, 0) + 1
        positive += row.positive_count
        negative += row.negative_count
    return {
        "total": len(rows),
        "by_dimension": by_dimension,
        "positive_signals": positive,
        "negative_signals": negative,
    }


# --------------------------------------------------------------------------------------
# 反馈写入与查询（FR4.1 / FR4.2）
# --------------------------------------------------------------------------------------


def submit_feedback(
    db: Session,
    *,
    actor: User,
    target_type: str,
    target_id: uuid.UUID,
    verdict: str,
    reason_tags: list[str] | None = None,
    comment: str | None = None,
    context: dict[str, Any] | None = None,
    request: Request | None = None,
) -> FeedbackItem:
    """提交或更新一条反馈（幂等）。"""
    try:
        target_type = FeedbackTargetType(target_type).value
    except ValueError as exc:
        raise ApiError(
            422,
            "INVALID_TARGET_TYPE",
            f"不支持的反馈目标类型 {target_type}；可选："
            + "、".join(item.value for item in FeedbackTargetType),
        ) from exc
    try:
        verdict = FeedbackVerdict(verdict).value
    except ValueError as exc:
        raise ApiError(
            422,
            "INVALID_VERDICT",
            f"不支持的反馈结论 {verdict}；可选：" + "、".join(item.value for item in FeedbackVerdict),
        ) from exc

    tags = normalize_tags([str(item) for item in (reason_tags or [])])[:MAX_REASON_TAGS]
    text = (comment or "").strip() or None
    if not tags and text is None:
        raise ApiError(422, "FEEDBACK_EMPTY", "请至少选择原因标签或填写说明")

    title, target_tags, category, topic = _target_meta(db, actor, target_type, target_id)
    component = resolve_component(target_type, context)

    existing = db.scalar(
        select(FeedbackItem).where(
            FeedbackItem.user_id == actor.id,
            FeedbackItem.target_type == target_type,
            FeedbackItem.target_id == target_id,
        )
    )
    if existing is not None:
        # 先撤回旧反馈对偏好库的影响，再写入新的，避免重复累加
        _adjust_preferences(
            db,
            user_id=actor.id,
            verdict=existing.verdict,
            reason_tags=list(existing.reason_tags or []),
            comment=existing.comment,
            tags=target_tags,
            category=category,
            topic=topic,
            reverse=True,
        )
        item = existing
        item.verdict = verdict
        item.reason_tags = tags
        item.comment = text
        item.context = dict(context or {})
        item.component = component
        item.target_title = (title or "")[:512] or None
    else:
        item = FeedbackItem(
            user_id=actor.id,
            target_type=target_type,
            target_id=target_id,
            target_title=(title or "")[:512] or None,
            verdict=verdict,
            reason_tags=tags,
            comment=text,
            context=dict(context or {}),
            component=component,
        )
        db.add(item)

    _adjust_preferences(
        db,
        user_id=actor.id,
        verdict=verdict,
        reason_tags=tags,
        comment=text,
        tags=target_tags,
        category=category,
        topic=topic,
    )
    db.commit()
    db.refresh(item)

    record_audit(
        db,
        action=AuditAction.feedback_submit,
        actor=actor,
        target_type=target_type,
        target_id=target_id,
        detail={
            "verdict": verdict,
            "component": component,
            "reason_tags": tags,
            "has_comment": text is not None,
            "updated": existing is not None,
        },
        request=request,
    )
    return item


def list_feedback(
    db: Session,
    *,
    user: User,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    verdict: str | None = None,
    component: str | None = None,
    mine: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> tuple[int, list[FeedbackItem]]:
    """查询反馈记录（普通用户仅本人，管理员可查全部）。"""
    conditions = []
    if user.role != UserRole.admin.value or mine:
        conditions.append(FeedbackItem.user_id == user.id)
    if target_type:
        conditions.append(FeedbackItem.target_type == target_type)
    if target_id is not None:
        conditions.append(FeedbackItem.target_id == target_id)
    if verdict:
        conditions.append(FeedbackItem.verdict == verdict)
    if component:
        conditions.append(FeedbackItem.component == component)

    total = db.scalar(select(func.count()).select_from(FeedbackItem).where(*conditions)) or 0
    rows = db.scalars(
        select(FeedbackItem)
        .where(*conditions)
        .order_by(FeedbackItem.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return total, list(rows)


def coverage(db: Session, *, target_type: str) -> dict[str, Any]:
    """某类产出物的反馈覆盖率（FR4.1：覆盖率 100% 的口径）。"""
    model_map = {
        FeedbackTargetType.idea.value: Idea,
        FeedbackTargetType.review.value: Review,
        FeedbackTargetType.brief.value: Brief,
        FeedbackTargetType.document.value: Document,
    }
    model = model_map.get(target_type)
    if model is None:
        raise ApiError(
            422,
            "INVALID_TARGET_TYPE",
            "覆盖率统计仅支持 idea / review / brief / document",
        )

    total_targets = db.scalar(select(func.count()).select_from(model)) or 0
    with_verdict = (
        db.scalar(
            select(func.count(func.distinct(FeedbackItem.target_id))).where(
                FeedbackItem.target_type == target_type,
                FeedbackItem.verdict.in_(list(POSITIVE_VERDICTS | NEGATIVE_VERDICTS)),
            )
        )
        or 0
    )
    return {
        "target_type": target_type,
        "targets": total_targets,
        "with_verdict": with_verdict,
        "coverage_rate": None if total_targets == 0 else round(with_verdict / total_targets, 4),
        "note": "覆盖率 = 有明确结论（有用/无用/不可行/理解错误/过时/跑题）的目标数 / 目标总数",
    }


def feedback_stats(
    db: Session,
    *,
    component: str | None = None,
    target_type: str | None = None,
) -> dict[str, Any]:
    """反馈统计（FR4.2 结构化存储率 + FR4.3 有用率基线）。"""
    conditions = []
    if component:
        conditions.append(FeedbackItem.component == component)
    if target_type:
        conditions.append(FeedbackItem.target_type == target_type)

    rows = db.scalars(select(FeedbackItem).where(*conditions)).all()
    total = len(rows)
    by_verdict: dict[str, int] = {}
    structured = 0
    for row in rows:
        by_verdict[row.verdict] = by_verdict.get(row.verdict, 0) + 1
        if (row.reason_tags or []) or row.comment:
            structured += 1

    useful = by_verdict.get(FeedbackVerdict.useful.value, 0)
    return {
        "total": total,
        "by_verdict": by_verdict,
        "useful": useful,
        "useful_rate": None if total == 0 else round(useful / total, 4),
        "structured": structured,
        "structured_rate": None if total == 0 else round(structured / total, 4),
        "component": component,
        "target_type": target_type,
        "note": "结构化存储率 = 含原因标签或自由文本的反馈占比（提交时已强制二选一，故恒为 100%）",
    }


def export_training_samples(
    db: Session, *, component: str | None = None, limit: int = 500
) -> list[dict[str, Any]]:
    """导出反馈样本（供 FR4.4「重训模型」二期使用：真实微调 / 偏好模型训练）。

    一期不训练新模型：本接口如实导出「上下文 + 结论 + 原因」样本，不伪造训练结果。
    """
    conditions = []
    if component:
        conditions.append(FeedbackItem.component == component)
    rows = db.scalars(
        select(FeedbackItem)
        .where(*conditions)
        .order_by(FeedbackItem.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "target_type": row.target_type,
            "target_id": str(row.target_id),
            "target_title": row.target_title,
            "component": row.component,
            "verdict": row.verdict,
            "reason_tags": list(row.reason_tags or []),
            "comment": row.comment,
            "context": dict(row.context or {}),
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]
