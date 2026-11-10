"""管理员接口：会员审核队列、审计日志查询。

对应需求 FR1.6（邮箱经管理员审核后加入）与 NFR4（审计日志）。
所有接口均要求角色为管理员，越权访问会被拦截并写入审计日志。
"""

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction, AuditLog
from app.models.user import User, UserStatus, utcnow
from app.schemas.audit import AuditLogPage, AuditLogPublic
from app.schemas.auth import ApproveRequest, ReviewRequest, UserPage, UserPublic
from app.services.audit import record_audit

router = APIRouter(prefix="/admin", tags=["管理员"])


@router.get("/users", response_model=UserPage, summary="用户列表（可按审核状态筛选）")
def list_users(
    status: UserStatus | None = Query(default=None, description="按账号状态筛选，如 pending"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> UserPage:
    """列出用户，默认按创建时间倒序。管理员用此页面处理审核队列。"""
    conditions = []
    if status is not None:
        conditions.append(User.status == status.value)

    total = db.scalar(select(func.count()).select_from(User).where(*conditions)) or 0
    rows = db.scalars(
        select(User)
        .where(*conditions)
        .order_by(User.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return UserPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[UserPublic.model_validate(row) for row in rows],
    )


@router.post("/users/{user_id}/approve", response_model=UserPublic, summary="通过审核并授予角色")
def approve_user(
    user_id: uuid.UUID,
    payload: ApproveRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> UserPublic:
    """通过审核。可同时指定角色，默认授予「会员」。"""
    target = db.get(User, user_id)
    if target is None:
        raise ApiError(404, "USER_NOT_FOUND", "用户不存在")
    if target.status == UserStatus.approved.value:
        raise ApiError(409, "ALREADY_APPROVED", "该用户已通过审核")

    target.status = UserStatus.approved.value
    target.role = payload.role.value
    target.reviewed_by = admin.id
    target.reviewed_at = utcnow()
    target.review_reason = payload.reason
    db.commit()
    db.refresh(target)

    record_audit(
        db,
        action=AuditAction.user_approve,
        actor=admin,
        target_type="user",
        target_id=target.id,
        reason=payload.reason,
        detail={"granted_role": target.role, "target_email": target.email},
        request=request,
    )
    return UserPublic.model_validate(target)


@router.post("/users/{user_id}/reject", response_model=UserPublic, summary="驳回注册申请")
def reject_user(
    user_id: uuid.UUID,
    payload: ReviewRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> UserPublic:
    """驳回申请，必须填写原因，便于申诉与追溯。"""
    if not payload.reason or not payload.reason.strip():
        raise ApiError(422, "REASON_REQUIRED", "驳回时必须填写原因")

    target = db.get(User, user_id)
    if target is None:
        raise ApiError(404, "USER_NOT_FOUND", "用户不存在")
    if target.status == UserStatus.approved.value:
        raise ApiError(409, "ALREADY_APPROVED", "该用户已通过审核，如需停用请走停用流程")

    target.status = UserStatus.rejected.value
    target.reviewed_by = admin.id
    target.reviewed_at = utcnow()
    target.review_reason = payload.reason.strip()
    db.commit()
    db.refresh(target)

    record_audit(
        db,
        action=AuditAction.user_reject,
        actor=admin,
        target_type="user",
        target_id=target.id,
        reason=target.review_reason,
        detail={"target_email": target.email},
        request=request,
    )
    return UserPublic.model_validate(target)


@router.get("/audit-logs", response_model=AuditLogPage, summary="审计日志（只读）")
def list_audit_logs(
    action: str | None = Query(default=None, description="按动作过滤，如 permission.denied"),
    result: str | None = Query(default=None, description="按结果过滤：success/failure/denied"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AuditLogPage:
    """查询审计日志。本接口只提供读取，不提供修改与删除。"""
    conditions = []
    if action:
        conditions.append(AuditLog.action == action)
    if result:
        conditions.append(AuditLog.result == result)

    total = db.scalar(select(func.count()).select_from(AuditLog).where(*conditions)) or 0
    rows = db.scalars(
        select(AuditLog)
        .where(*conditions)
        .order_by(AuditLog.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return AuditLogPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[AuditLogPublic.model_validate(row) for row in rows],
    )
