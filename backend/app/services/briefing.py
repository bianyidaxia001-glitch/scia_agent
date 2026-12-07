"""简报生成与审核（FR1.4 / FR1.5）。

设计原则：
- **规则驱动、可追溯**：推荐理由由「命中的关键词 + 来源 + 刊名/年份」构成，
  不做无依据的生成；后续接入 LLM 增强时用于 A/B 对照（FR4.3）。
- **强制审核**：draft → pending_review → approved → sent；只有 approved 才能发送，
  接口层不提供任何绕过审核直接发送的路径。
- **审核后不可改内容**：approved/sent 状态下禁止修改条目，避免「审核通过后再改内容」。
"""

import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.audit import AuditAction
from app.models.brief import Brief, BriefDelivery, BriefItem, BriefPeriod, BriefStatus
from app.services.rich_text import html_to_plain
from app.models.search import KeywordGroup, SearchHit, SearchRun
from app.models.user import User, UserRole, UserStatus, utcnow
from app.services import delivery, keyword_groups
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

PERIOD_LABELS = {
    BriefPeriod.daily.value: "每日",
    BriefPeriod.weekly.value: "每周",
    BriefPeriod.manual.value: "手动",
}

SNIPPET_LENGTH = 300


def _snippet(abstract: str | None) -> str | None:
    """摘要 → 简报里的短摘录。

    ## 为什么必须先 `html_to_plain` 再截断（2026-12-07）

    原来写的是 `(abstract or "")[:300]` —— 直接切片。而部分文献的
    `abstract` 是从 Crossref / MDPI 抓来的**原始 HTML**（演示库里 199 篇中有 1 篇），
    于是简报详情里那一列显示成 `&lt;div class=&quot;section abstract&quot;&gt;…`，
    而前端用的是 `{{ }}` 插值（会转义），所以用户看到的就是这串标记本身。

    更糟的是**先截断再去标签也不行**：300 字可能正好切在标签中间。
    正确顺序只有一种 —— 先转纯文本，再截断。

    这也是 `rich_text.html_to_plain` 的既有契约：非 HTML 原样返回（strip 后），
    所以纯文本摘要不受影响。
    """
    plain = html_to_plain(abstract)
    if not plain:
        return None
    return plain[:SNIPPET_LENGTH]


def build_recommend_reason(hit: SearchHit) -> str:
    """由命中信息构造可复核的推荐理由（不生成任何无依据内容）。"""
    parts: list[str] = []
    if hit.score_reason:
        parts.append(hit.score_reason)
    context: list[str] = []
    if hit.venue:
        context.append(f"发表于《{hit.venue}》")
    if hit.year:
        context.append(f"{hit.year} 年")
    if hit.source:
        context.append(f"来源 {hit.source}")
    if context:
        parts.append("，".join(context))
    return ("；".join(parts) or "与关键词组相关")[:500]


def generate_brief(
    db: Session,
    *,
    actor: User,
    group: KeywordGroup | None = None,
    period: BriefPeriod = BriefPeriod.manual,
    lookback_hours: int | None = None,
    max_items: int | None = None,
    min_score: float | None = None,
    request: Request | None = None,
    on_progress: Callable[[str, int, int], None] | None = None,
) -> Brief:
    """基于检索命中生成简报（状态为 draft，需提交审核后才能发送）。

    ## `on_progress`（B2-7，2026-12-04）

    这个函数**不调大模型**：候选来自 `search_hits`，推荐理由是规则拼的，
    实测 10–80ms。所以它不是为了「让用户等得下去」而报进度，
    是为了让 job 浮窗在**万一**卡住（库锁、几万条命中打分）时能看出走到哪一步。

    两阶段：筛命中 → 写库。中间那个点正好是「查完了、还没开始插」——
    真卡住时这两个状态的含义完全不同（前者要查索引，后者要查事务）。
    """
    settings = get_settings()
    started = time.perf_counter()

    if on_progress is not None:
        on_progress("正在筛选时间窗内的新命中", 0, 2)

    lookback_hours = lookback_hours or settings.BRIEF_LOOKBACK_HOURS
    max_items = max_items or settings.BRIEF_MAX_ITEMS
    min_score = settings.BRIEF_MIN_SCORE if min_score is None else min_score
    since = datetime.now(UTC) - timedelta(hours=lookback_hours)

    visible_groups = select(KeywordGroup.id).where(keyword_groups.visible_condition(actor))
    # 已被既往简报引用过的命中不再重复推送
    used_hit_ids = select(BriefItem.hit_id).where(BriefItem.hit_id.is_not(None))

    conditions = [
        SearchHit.created_at >= since,
        SearchHit.group_id.in_(visible_groups),
        SearchHit.relevance_score >= min_score,
        SearchHit.id.not_in(used_hit_ids),
    ]
    if group is not None:
        conditions.append(SearchHit.group_id == group.id)

    candidates = db.scalars(
        select(SearchHit)
        .where(*conditions)
        .order_by(SearchHit.relevance_score.desc(), SearchHit.created_at.desc())
        .limit(max_items * 5)
    ).all()

    # 同一篇文献在多源出现时只保留得分最高的一条
    best: dict[str, SearchHit] = {}
    for hit in candidates:
        current = best.get(hit.dedup_key)
        if current is None or hit.relevance_score > current.relevance_score:
            best[hit.dedup_key] = hit
    selected = sorted(best.values(), key=lambda item: item.relevance_score, reverse=True)[:max_items]

    if not selected:
        raise ApiError(
            422,
            "NO_BRIEF_CANDIDATES",
            "时间窗内没有符合条件的新命中：请先执行检索，或放宽最低相关性得分/时间范围",
        )

    group_label = group.name if group is not None else "全部关键词组"
    period_label = PERIOD_LABELS.get(period.value, "手动")
    today = datetime.now(UTC).strftime("%Y-%m-%d")

    if on_progress is not None:
        on_progress(f"正在写入 {len(selected)} 条命中", 1, 2)

    # 追溯来源批次：便于回答「这条简报内容来自哪次检索」
    source_run = db.get(SearchRun, selected[0].run_id)
    brief = Brief(
        title=f"{group_label}·{period_label}文献简报（{today}）"[:256],
        period=period.value,
        status=BriefStatus.draft.value,
        owner_id=actor.id,
        # 管理员基于共享关键词组生成的简报可群发给全部已审核会员
        is_broadcast=bool(
            group is not None and group.is_shared and actor.role == UserRole.admin.value
        ),
        group_id=group.id if group is not None else None,
        batch_id=source_run.batch_id if source_run is not None else None,
        items_count=len(selected),
        top_score=selected[0].relevance_score,
    )
    db.add(brief)
    db.flush()

    for rank, hit in enumerate(selected, start=1):
        db.add(
            BriefItem(
                brief_id=brief.id,
                hit_id=hit.id,
                rank=rank,
                title=hit.title,
                authors=list(hit.authors or []),
                venue=hit.venue,
                year=hit.year,
                doi=hit.doi,
                url=hit.url,
                source=hit.source,
                abstract_snippet=_snippet(hit.abstract),
                relevance_score=hit.relevance_score,
                recommend_reason=build_recommend_reason(hit),
            )
        )

    brief.generation_ms = int((time.perf_counter() - started) * 1000)
    db.commit()
    db.refresh(brief)

    if on_progress is not None:
        # 收尾报满：停在 1/2 会让浮窗显示「正在写入」而任务已经结束
        on_progress(f"已生成 {brief.items_count} 条", 2, 2)

    record_audit(
        db,
        action=AuditAction.brief_generate,
        actor=actor,
        target_type="brief",
        target_id=brief.id,
        detail={
            "group": group_label,
            "items": brief.items_count,
            "generation_ms": brief.generation_ms,
            "min_score": min_score,
            "lookback_hours": lookback_hours,
        },
        request=request,
    )
    return brief


def submit_for_review(
    db: Session, *, brief: Brief, actor: User, request: Request | None = None
) -> Brief:
    """提交审核（草稿或被驳回后可重新提交）。"""
    if brief.status not in {BriefStatus.draft.value, BriefStatus.rejected.value}:
        raise ApiError(409, "INVALID_BRIEF_STATUS", "只有草稿或被驳回的简报可以提交审核")
    brief.status = BriefStatus.pending_review.value
    brief.review_reason = None
    db.commit()
    db.refresh(brief)
    record_audit(
        db,
        action=AuditAction.brief_submit,
        actor=actor,
        target_type="brief",
        target_id=brief.id,
        detail={"items": brief.items_count},
        request=request,
    )
    return brief


def update_brief(
    db: Session,
    *,
    brief: Brief,
    actor: User,
    title: str | None = None,
    remove_item_ids: list[uuid.UUID] | None = None,
    request: Request | None = None,
) -> Brief:
    """修改简报（仅 draft/pending_review 可改；审核通过后禁止改内容）。"""
    if brief.status not in {BriefStatus.draft.value, BriefStatus.pending_review.value}:
        raise ApiError(
            409, "INVALID_BRIEF_STATUS", "审核通过或已发送的简报不可修改内容，请驳回后重新生成"
        )

    changes: list[str] = []

    if title is not None and title.strip():
        brief.title = title.strip()[:256]
        changes.append("title")

    if remove_item_ids:
        items = db.scalars(
            select(BriefItem).where(
                BriefItem.brief_id == brief.id, BriefItem.id.in_(remove_item_ids)
            )
        ).all()
        for item in items:
            db.delete(item)
        db.flush()
        remaining = db.scalars(
            select(BriefItem).where(BriefItem.brief_id == brief.id).order_by(BriefItem.rank)
        ).all()
        for index, item in enumerate(remaining, start=1):
            item.rank = index
        brief.items_count = len(remaining)
        brief.top_score = remaining[0].relevance_score if remaining else None
        changes.append(f"remove_items={len(items)}")

    if not changes:
        raise ApiError(422, "NOTHING_TO_UPDATE", "没有需要修改的内容")

    db.commit()
    db.refresh(brief)
    record_audit(
        db,
        action=AuditAction.brief_update,
        actor=actor,
        target_type="brief",
        target_id=brief.id,
        detail={"changes": changes},
        request=request,
    )
    return brief


def approve_brief(
    db: Session,
    *,
    brief: Brief,
    actor: User,
    reason: str | None = None,
    scheduled_send_at: datetime | None = None,
    request: Request | None = None,
) -> Brief:
    """审核通过（FR1.5）。默认立即进入发送队列。"""
    if actor.role != UserRole.admin.value:
        raise ApiError(403, "PERMISSION_DENIED", "只有管理员可以审核简报")
    if brief.status != BriefStatus.pending_review.value:
        raise ApiError(409, "INVALID_BRIEF_STATUS", "只有待审核的简报可以通过审核")

    brief.status = BriefStatus.approved.value
    brief.reviewed_by = actor.id
    brief.reviewed_at = utcnow()
    brief.review_reason = reason
    brief.scheduled_send_at = scheduled_send_at or datetime.now(UTC)
    db.commit()
    db.refresh(brief)
    record_audit(
        db,
        action=AuditAction.brief_approve,
        actor=actor,
        target_type="brief",
        target_id=brief.id,
        reason=reason,
        detail={"scheduled_send_at": brief.scheduled_send_at.isoformat() if brief.scheduled_send_at else None},
        request=request,
    )
    return brief


def reject_brief(
    db: Session, *, brief: Brief, actor: User, reason: str, request: Request | None = None
) -> Brief:
    """驳回（必须填写原因）。"""
    if actor.role != UserRole.admin.value:
        raise ApiError(403, "PERMISSION_DENIED", "只有管理员可以审核简报")
    if not reason or not reason.strip():
        raise ApiError(422, "REASON_REQUIRED", "驳回时必须填写原因")
    if brief.status != BriefStatus.pending_review.value:
        raise ApiError(409, "INVALID_BRIEF_STATUS", "只有待审核的简报可以驳回")

    brief.status = BriefStatus.rejected.value
    brief.reviewed_by = actor.id
    brief.reviewed_at = utcnow()
    brief.review_reason = reason.strip()
    db.commit()
    db.refresh(brief)
    record_audit(
        db,
        action=AuditAction.brief_reject,
        actor=actor,
        target_type="brief",
        target_id=brief.id,
        reason=brief.review_reason,
        request=request,
    )
    return brief


def recipients_for(db: Session, brief: Brief) -> list[User]:
    """确定收件人：简报所有者；群发时额外包含全部已审核会员。"""
    owner = db.get(User, brief.owner_id)
    recipients: list[User] = []
    if owner is not None and owner.status == UserStatus.approved.value:
        recipients.append(owner)

    if brief.is_broadcast and owner is not None and owner.role == UserRole.admin.value:
        members = db.scalars(
            select(User).where(User.status == UserStatus.approved.value).order_by(User.created_at)
        ).all()
        known = {user.id for user in recipients}
        recipients.extend(user for user in members if user.id not in known)
    return recipients


def send_brief(
    db: Session,
    *,
    brief: Brief,
    actor: User | None = None,
    email_sender: delivery.EmailSender | None = None,
    request: Request | None = None,
) -> tuple[Brief, list[BriefDelivery]]:
    """发送已审核通过的简报（未通过审核一律拒绝）。"""
    if brief.status != BriefStatus.approved.value:
        raise ApiError(
            409,
            "BRIEF_NOT_APPROVED",
            "简报未通过审核，不能发送（禁止绕过审核发送）",
        )

    items = list(
        db.scalars(
            select(BriefItem).where(BriefItem.brief_id == brief.id).order_by(BriefItem.rank)
        ).all()
    )
    recipients = recipients_for(db, brief)
    if not recipients:
        raise ApiError(422, "NO_RECIPIENT", "没有可投递的收件人（收件人账号可能未通过审核）")

    records = delivery.deliver_brief(
        db, brief=brief, recipients=recipients, items=items, email_sender=email_sender
    )
    db.add_all(records)

    brief.status = BriefStatus.sent.value
    brief.sent_at = utcnow()
    db.commit()
    db.refresh(brief)

    record_audit(
        db,
        action=AuditAction.brief_send,
        actor=actor,
        target_type="brief",
        target_id=brief.id,
        detail={
            "recipients": len(recipients),
            "channels": sorted({record.channel for record in records}),
            "statuses": {
                record.channel: record.status for record in records if record.recipient_id == brief.owner_id
            },
        },
        request=request,
    )
    return brief, records


def find_due_briefs(db: Session, *, now: datetime | None = None) -> list[Brief]:
    """找出已审核通过且到达发送时间的简报（供定时发送任务使用）。"""
    moment = now or datetime.now(UTC)
    return list(
        db.scalars(
            select(Brief)
            .where(
                Brief.status == BriefStatus.approved.value,
                Brief.scheduled_send_at.is_not(None),
                Brief.scheduled_send_at <= moment,
            )
            .order_by(Brief.scheduled_send_at)
        ).all()
    )
