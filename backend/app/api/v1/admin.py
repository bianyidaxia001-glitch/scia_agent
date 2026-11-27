"""管理员接口：会员审核队列、审计日志查询。

对应需求 FR1.6（邮箱经管理员审核后加入）与 NFR4（审计日志）。
所有接口均要求角色为管理员，越权访问会被拦截并写入审计日志。
"""

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_admin, require_roles
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction, AuditLog
from app.models.user import User, UserRole, UserStatus, utcnow
from app.schemas.audit import AuditLogPage, AuditLogPublic
from app.schemas.auth import (
    ApproveRequest,
    AssignMentorRequest,
    ReviewRequest,
    UserPage,
    UserPublic,
)
from app.schemas.mentor import MentorOverviewResponse, StudentDetailResponse
from app.services import mentor_view
from app.services.audit import record_audit

router = APIRouter(prefix="/admin", tags=["管理员"])

# 导师工作台：mentor 自己能看名下学生，admin 能看全部学生。
# 不复用 require_admin——导师不是管理员，不能进审核队列；
# 也不放宽 get_visible——这里是独立的统计视图，只出数字与标题。
require_mentor_view = require_roles(UserRole.mentor, UserRole.admin)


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


@router.post("/users/{user_id}/assign-mentor", response_model=UserPublic, summary="给学生指定 / 更换 / 解除导师")
def assign_mentor(
    user_id: uuid.UUID,
    payload: AssignMentorRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> UserPublic:
    """把 member 挂到某个导师名下；`mentor_id` 传 null 解除绑定。

    校验顺序与理由：
    - 目标用户必须**已通过审核**——未审核/被驳回的账号还登录不了，
      挂在导师名下只会让导师工作台出现「幽灵学生」；
    - 导师必须存在、已审核、且角色为 admin/mentor——把学生挂到一个
      尚未通过的账号上，导师登录不了，学生就永远没人看。
    - 角色变更不在这里做：授 mentor 角色走审核接口（approve），职责分开。
    """
    target = db.get(User, user_id)
    if target is None:
        raise ApiError(404, "USER_NOT_FOUND", "用户不存在")
    if target.status != UserStatus.approved.value:
        raise ApiError(409, "USER_NOT_APPROVED", "该账号尚未通过审核，不能指定导师")
    # 只有「学生」能被指派导师（2026-11-27 补）。
    # 原来只校验导师一侧的角色，不校验被指派者：管理员误把一位导师挂到
    # 另一位导师名下后，对方工作台会把他当学生列出来（mentor 分支原本也没有
    # 角色过滤，2026-11-27 一并补上，见 services/mentor_view.py）。
    if target.role != UserRole.member.value:
        raise ApiError(
            409,
            "USER_NOT_STUDENT",
            "只有学生账号可以指定导师（该账号是导师或管理员）",
        )

    if payload.mentor_id is None:
        old_mentor_id = target.mentor_id
        target.mentor_id = None
        db.commit()
        db.refresh(target)
        record_audit(
            db,
            action=AuditAction.user_assign_mentor,
            actor=admin,
            target_type="user",
            target_id=target.id,
            detail={"action": "unbind", "old_mentor_id": str(old_mentor_id) if old_mentor_id else None},
            request=request,
        )
        return UserPublic.model_validate(target)

    mentor = db.get(User, payload.mentor_id)
    if mentor is None:
        raise ApiError(404, "MENTOR_NOT_FOUND", "导师账号不存在")
    if mentor.status != UserStatus.approved.value:
        raise ApiError(409, "MENTOR_NOT_APPROVED", "导师账号尚未通过审核")
    if mentor.role not in (UserRole.mentor.value, UserRole.admin.value):
        raise ApiError(
            409,
            "MENTOR_INVALID_ROLE",
            "该账号不是导师（mentor）或管理员，不能接收学生",
        )
    if mentor.id == target.id:
        raise ApiError(409, "MENTOR_IS_SELF", "不能把自己设为自己的导师")

    old_mentor_id = target.mentor_id
    target.mentor_id = mentor.id
    db.commit()
    db.refresh(target)

    record_audit(
        db,
        action=AuditAction.user_assign_mentor,
        actor=admin,
        target_type="user",
        target_id=target.id,
        detail={
            "mentor_id": str(mentor.id),
            "mentor_email": mentor.email,
            "old_mentor_id": str(old_mentor_id) if old_mentor_id else None,
            "student_email": target.email,
        },
        request=request,
    )
    return UserPublic.model_validate(target)


@router.get("/mentor/overview", response_model=MentorOverviewResponse, summary="导师工作台：名下学生统计")
def mentor_overview(
    viewer: User = Depends(require_mentor_view),
    db: Session = Depends(get_db),
) -> MentorOverviewResponse:
    """每个学生一行：文献 / 选题 / 实验的实时统计与最近活动时间。

    mentor 看名下学生，admin 看全部已审核会员；统计是现场 SQL 查询，
    学生删数据后数字同步变化，不存快照。
    """
    return mentor_view.overview(db, viewer)


@router.get(
    "/mentor/students/{student_id}",
    response_model=StudentDetailResponse,
    summary="导师工作台：单个学生明细",
)
def mentor_student_detail(
    student_id: uuid.UUID,
    viewer: User = Depends(require_mentor_view),
    db: Session = Depends(get_db),
) -> StudentDetailResponse:
    """统计 + 三类记录的最近标题（各 10 条）。

    越权（查非自己名下学生）返回 404 而非 403，与「学生不存在」响应
    完全一致，无法通过枚举 id 探测其他导师的学生是否存在。
    """
    return mentor_view.student_detail(db, viewer, student_id)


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
