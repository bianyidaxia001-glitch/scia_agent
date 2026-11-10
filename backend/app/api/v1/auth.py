"""认证接口：注册申请（需管理员审核）、登录、当前用户信息。

对应需求 FR1.6：邮箱经管理员审核后加入；未审核邮箱无法登录、无法接收简报。
"""

import logging

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.security import create_access_token, hash_password, verify_password
from app.db.session import get_db
from app.models.audit import AuditAction, AuditResult
from app.models.user import User, UserRole, UserStatus, utcnow
from app.schemas.auth import (
    LoginRequest,
    RegisterRequest,
    RegisterResponse,
    TokenResponse,
    UserPublic,
)
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["认证"])


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
    summary="注册申请（提交后需管理员审核）",
)
def register(
    payload: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> RegisterResponse:
    """提交注册申请。不直接开通账号，必须由管理员审核通过（禁止绕过审核）。"""
    if db.scalar(select(User).where(User.email == payload.email)) is not None:
        raise ApiError(409, "EMAIL_ALREADY_REGISTERED", "该邮箱已提交过申请")
    if db.scalar(select(User).where(User.username == payload.username)) is not None:
        raise ApiError(409, "USERNAME_TAKEN", "该用户名已被占用")

    user = User(
        email=payload.email,
        username=payload.username,
        full_name=payload.full_name,
        hashed_password=hash_password(payload.password),
        role=UserRole.member.value,
        status=UserStatus.pending.value,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    record_audit(
        db,
        action=AuditAction.user_register,
        actor=user,
        target_type="user",
        target_id=user.id,
        detail={"email": user.email, "username": user.username},
        request=request,
    )
    return RegisterResponse(user=UserPublic.model_validate(user))


@router.post("/login", response_model=TokenResponse, summary="登录")
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """登录。未通过审核的账号一律拒绝，并记录审计。"""
    user = db.scalar(select(User).where(User.email == payload.email))

    # 账号不存在与密码错误返回同一提示，避免账号枚举
    if user is None or not verify_password(payload.password, user.hashed_password):
        record_audit(
            db,
            action=AuditAction.login_failed,
            result=AuditResult.failure,
            actor_email=payload.email,
            reason="邮箱或密码错误",
            request=request,
        )
        raise ApiError(401, "INVALID_CREDENTIALS", "邮箱或密码错误")

    if user.status != UserStatus.approved.value:
        record_audit(
            db,
            action=AuditAction.login_blocked,
            result=AuditResult.denied,
            actor=user,
            target_type="user",
            target_id=user.id,
            reason=f"账号状态：{user.status}",
            request=request,
        )
        raise ApiError(403, "ACCOUNT_NOT_APPROVED", "账号未通过管理员审核，暂时无法登录")

    token, _expires_at = create_access_token(str(user.id))
    user.last_login_at = utcnow()
    db.commit()
    db.refresh(user)

    record_audit(
        db,
        action=AuditAction.login_success,
        actor=user,
        target_type="user",
        target_id=user.id,
        request=request,
    )

    settings = get_settings()
    return TokenResponse(
        access_token=token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserPublic.model_validate(user),
    )


@router.get("/me", response_model=UserPublic, summary="当前登录用户信息")
def read_me(current_user: User = Depends(get_current_user)) -> UserPublic:
    """返回当前用户信息。"""
    return UserPublic.model_validate(current_user)
