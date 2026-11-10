"""简报接口（FR1.4 生成与内容 / FR1.5 审核与发送）。

权限与可见性：
- 简报可见范围：本人创建的 + 管理员可见全部；
- 修改/提交：本人或管理员；
- **审核（通过/驳回）：仅管理员**；
- 发送：本人或管理员，但服务层强制要求状态为 `approved`（禁止绕过审核）。
"""

import logging
import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import delete, func, or_, select, true
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction, AuditResult
from app.models.brief import Brief, BriefDelivery, BriefItem, BriefStatus
from app.models.search import KeywordGroup
from app.models.user import User, UserRole
from app.schemas.brief import (
    BriefApproveRequest,
    BriefDeliveryPublic,
    BriefDetail,
    BriefItemPublic,
    BriefPage,
    BriefPublic,
    BriefRejectRequest,
    BriefSendResult,
    BriefUpdateRequest,
    DeliveryStats,
    GenerateBriefRequest,
    SchedulerRunResult,
)
from app.services import briefing, keyword_groups, scheduler
from app.services.audit import record_audit
from app.services.delivery import delivery_stats

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/briefs", tags=["简报（FR1.4 / FR1.5）"])


def _visible_condition(user: User):
    """简报可见范围：管理员全部，其余仅本人。"""
    if user.role == UserRole.admin.value:
        return true()
    return or_(Brief.owner_id == user.id)


def _owner_display(db: Session, owner_id: uuid.UUID) -> str | None:
    owner = db.get(User, owner_id)
    if owner is None:
        return None
    return owner.full_name or owner.username


def _group_name_map(db: Session, group_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not group_ids:
        return {}
    rows = db.execute(
        select(KeywordGroup.id, KeywordGroup.name).where(KeywordGroup.id.in_(group_ids))
    ).all()
    return {row[0]: row[1] for row in rows}


def _to_public(db: Session, brief: Brief, names: dict[uuid.UUID, str] | None = None) -> BriefPublic:
    data = BriefPublic.model_validate(brief)
    data.owner_display_name = _owner_display(db, brief.owner_id)
    if brief.group_id is not None:
        mapping = names if names is not None else _group_name_map(db, {brief.group_id})
        data.group_name = mapping.get(brief.group_id)
    return data


def _to_detail(db: Session, brief: Brief) -> BriefDetail:
    items = db.scalars(
        select(BriefItem).where(BriefItem.brief_id == brief.id).order_by(BriefItem.rank)
    ).all()
    data = BriefDetail.model_validate(brief)
    data.owner_display_name = _owner_display(db, brief.owner_id)
    if brief.group_id is not None:
        data.group_name = _group_name_map(db, {brief.group_id}).get(brief.group_id)
    data.items = [BriefItemPublic.model_validate(item) for item in items]
    return data


def _get_brief(
    db: Session,
    user: User,
    brief_id: uuid.UUID,
    *,
    for_modify: bool = False,
    request: Request | None = None,
) -> Brief:
    """按可见范围读取简报；不可见按不存在处理，越权修改写明原因并写审计。"""
    brief = db.get(Brief, brief_id)
    if brief is None:
        raise ApiError(404, "BRIEF_NOT_FOUND", "简报不存在")

    is_owner = brief.owner_id == user.id
    is_admin = user.role == UserRole.admin.value
    if not (is_owner or is_admin):
        raise ApiError(404, "BRIEF_NOT_FOUND", "简报不存在")

    if for_modify and not (is_owner or is_admin):
        if request is not None:
            record_audit(
                db,
                action=AuditAction.permission_denied,
                result=AuditResult.denied,
                actor=user,
                target_type="brief",
                target_id=brief.id,
                reason="尝试修改他人简报",
                request=request,
            )
        raise ApiError(403, "PERMISSION_DENIED", "只能操作自己的简报")
    return brief


@router.post(
    "/generate",
    response_model=BriefDetail,
    status_code=status.HTTP_201_CREATED,
    summary="生成简报（草稿，需提交审核后才能发送）",
)
def generate_brief(
    payload: GenerateBriefRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BriefDetail:
    """基于时间窗内的检索命中生成简报。

    数据来源为 `search_hits`：只选取当前用户可见关键词组下、得分达标、且未被既往简报引用过的命中。
    """
    group = None
    if payload.group_id is not None:
        group = db.get(KeywordGroup, payload.group_id)
        if group is None or not keyword_groups.is_visible(current_user, group):
            raise ApiError(404, "KEYWORD_GROUP_NOT_FOUND", "关键词组不存在")

    brief = briefing.generate_brief(
        db,
        actor=current_user,
        group=group,
        period=payload.period,
        lookback_hours=payload.lookback_hours,
        max_items=payload.max_items,
        min_score=payload.min_score,
        request=request,
    )
    return _to_detail(db, brief)


@router.get("/delivery-stats", response_model=DeliveryStats, summary="投递统计（管理员，发送成功率）")
def get_delivery_stats(
    admin: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DeliveryStats:
    """统计口径：成功率 = success / (success + failed)，通道未配置的 skipped 不计入分母。"""
    if admin.role != UserRole.admin.value:
        raise ApiError(403, "PERMISSION_DENIED", "只有管理员可以查看全局投递统计")
    return DeliveryStats(**delivery_stats(db))


@router.post(
    "/scheduler/run-searches",
    response_model=SchedulerRunResult,
    summary="手动触发定时检索扫描（管理员，运维/验收用）",
)
def trigger_scheduled_searches(
    request: Request,
    admin: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SchedulerRunResult:
    """立即执行一次「到期关键词组扫描」，等价于 Celery Beat 的一个周期。"""
    if admin.role != UserRole.admin.value:
        raise ApiError(403, "PERMISSION_DENIED", "只有管理员可以手动触发定时任务")
    summary = scheduler.run_due_searches(db)
    record_audit(
        db,
        action=AuditAction.scheduled_search,
        actor=admin,
        target_type="scheduler",
        detail={"trigger": "manual", **summary},
        request=request,
    )
    return SchedulerRunResult(
        task="run_scheduled_searches",
        summary=summary,
        message=f"到期关键词组 {summary['due_groups']} 个，已执行 {summary['executed_groups']} 个，共 {summary['total_results']} 条结果",
    )


@router.post(
    "/scheduler/dispatch",
    response_model=SchedulerRunResult,
    summary="手动触发简报发送扫描（管理员，运维/验收用）",
)
def trigger_dispatch(
    request: Request,
    admin: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SchedulerRunResult:
    """立即执行一次「待发送简报扫描」，等价于 Celery Beat 的一个周期。"""
    if admin.role != UserRole.admin.value:
        raise ApiError(403, "PERMISSION_DENIED", "只有管理员可以手动触发定时任务")
    summary = scheduler.dispatch_due_briefs(db)
    record_audit(
        db,
        action=AuditAction.scheduled_search,
        actor=admin,
        target_type="scheduler",
        detail={"trigger": "manual_dispatch", **summary},
        request=request,
    )
    return SchedulerRunResult(
        task="dispatch_due_briefs",
        summary=summary,
        message=f"到期待发送简报 {summary['due_briefs']} 封，已发送 {summary['sent_briefs']} 封",
    )


@router.get("", response_model=BriefPage, summary="简报列表")
def list_briefs(
    status_filter: str | None = Query(default=None, alias="status", max_length=20),
    group_id: uuid.UUID | None = Query(default=None),
    mine: bool = Query(default=False, description="仅看自己作为收件人的简报"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BriefPage:
    """列出可见简报；管理员可用 status=pending_review 查看审核队列。"""
    conditions = [_visible_condition(current_user)]
    if status_filter:
        conditions.append(Brief.status == status_filter)
    if group_id is not None:
        conditions.append(Brief.group_id == group_id)
    if mine:
        conditions.append(Brief.owner_id == current_user.id)

    total = db.scalar(select(func.count()).select_from(Brief).where(*conditions)) or 0
    rows = db.scalars(
        select(Brief)
        .where(*conditions)
        .order_by(Brief.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    names = _group_name_map(db, {row.group_id for row in rows if row.group_id is not None})

    return BriefPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[_to_public(db, row, names) for row in rows],
    )


@router.get("/{brief_id}", response_model=BriefDetail, summary="简报详情（含条目）")
def get_brief(
    brief_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BriefDetail:
    """读取简报详情。"""
    return _to_detail(db, _get_brief(db, current_user, brief_id))


@router.patch("/{brief_id}", response_model=BriefDetail, summary="修改简报（仅草稿/待审核）")
def update_brief(
    brief_id: uuid.UUID,
    payload: BriefUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BriefDetail:
    """修改标题或移除条目；审核通过后禁止修改内容。"""
    brief = _get_brief(db, current_user, brief_id, for_modify=True, request=request)
    briefing.update_brief(
        db,
        brief=brief,
        actor=current_user,
        title=payload.title,
        remove_item_ids=payload.remove_item_ids,
        request=request,
    )
    return _to_detail(db, brief)


@router.post("/{brief_id}/submit", response_model=BriefDetail, summary="提交审核")
def submit_brief(
    brief_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BriefDetail:
    """把草稿提交到审核队列（被驳回的简报可修改后重新提交）。"""
    brief = _get_brief(db, current_user, brief_id, for_modify=True, request=request)
    briefing.submit_for_review(db, brief=brief, actor=current_user, request=request)
    return _to_detail(db, brief)


@router.post("/{brief_id}/approve", response_model=BriefDetail, summary="审核通过（管理员）")
def approve_brief(
    brief_id: uuid.UUID,
    payload: BriefApproveRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BriefDetail:
    """审核通过后进入发送队列；`scheduled_send_at` 留空表示立即发送。"""
    brief = _get_brief(db, current_user, brief_id, request=request)
    briefing.approve_brief(
        db,
        brief=brief,
        actor=current_user,
        reason=payload.reason,
        scheduled_send_at=payload.scheduled_send_at,
        request=request,
    )
    return _to_detail(db, brief)


@router.post("/{brief_id}/reject", response_model=BriefDetail, summary="驳回（管理员）")
def reject_brief(
    brief_id: uuid.UUID,
    payload: BriefRejectRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BriefDetail:
    """驳回并记录原因（原因必填）。"""
    brief = _get_brief(db, current_user, brief_id, request=request)
    briefing.reject_brief(
        db, brief=brief, actor=current_user, reason=payload.reason, request=request
    )
    return _to_detail(db, brief)


@router.post("/{brief_id}/send", response_model=BriefSendResult, summary="发送简报")
def send_brief(
    brief_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BriefSendResult:
    """立即发送已审核通过的简报（未通过审核返回 409）。"""
    brief = _get_brief(db, current_user, brief_id, request=request)
    brief, records = briefing.send_brief(db, brief=brief, actor=current_user, request=request)
    delivered = sum(1 for record in records if record.status == "success")
    skipped = sum(1 for record in records if record.status == "skipped")
    failed = sum(1 for record in records if record.status == "failed")
    return BriefSendResult(
        brief=_to_public(db, brief),
        deliveries=[BriefDeliveryPublic.model_validate(record) for record in records],
        message=(
            f"投递成功 {delivered} 条、失败 {failed} 条、跳过 {skipped} 条"
            "（未配置 SMTP 时邮件投递会被跳过，详见投递统计）"
        ),
    )


@router.get(
    "/{brief_id}/deliveries", response_model=list[BriefDeliveryPublic], summary="简报投递记录"
)
def list_deliveries(
    brief_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[BriefDeliveryPublic]:
    """查看某封简报的投递明细（成功/失败/跳过与原因）。"""
    brief = _get_brief(db, current_user, brief_id)
    rows = db.scalars(
        select(BriefDelivery)
        .where(BriefDelivery.brief_id == brief.id)
        .order_by(BriefDelivery.created_at)
    ).all()
    return [BriefDeliveryPublic.model_validate(row) for row in rows]


@router.delete("/{brief_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除简报")
def delete_brief(
    brief_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """删除简报（已发送的简报不可删除，保留投递留痕）。"""
    brief = _get_brief(db, current_user, brief_id, for_modify=True, request=request)
    if brief.status == BriefStatus.sent.value:
        raise ApiError(409, "INVALID_BRIEF_STATUS", "已发送的简报不可删除（需保留投递记录）")
    title = brief.title

    db.execute(delete(BriefItem).where(BriefItem.brief_id == brief.id))
    db.execute(delete(BriefDelivery).where(BriefDelivery.brief_id == brief.id))
    db.delete(brief)
    db.commit()

    record_audit(
        db,
        action=AuditAction.brief_update,
        actor=current_user,
        target_type="brief",
        target_id=brief_id,
        detail={"action": "delete", "title": title},
        request=request,
    )
