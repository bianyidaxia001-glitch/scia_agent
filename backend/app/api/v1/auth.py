"""认证接口：注册申请（需管理员审核）、登录、当前用户信息。

对应需求 FR1.6：邮箱经管理员审核后加入；未审核邮箱无法登录、无法接收简报。
"""

import logging
import uuid

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.security import create_access_token, hash_password, verify_password
from app.db.session import get_db
from app.models.audit import AuditAction, AuditResult
from app.models.organization import Organization
from app.models.user import User, UserRole, UserStatus, utcnow
from app.schemas.auth import (
    LoginRequest,
    RegisterRequest,
    RegisterResponse,
    TokenResponse,
    UserPublic,
)
from app.services.audit import record_audit
from app.services.login_guard import (
    LoginLocked,
    check_login_allowed,
    check_register_allowed,
    failure_hint,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["认证"])


def _default_org_id(db: Session) -> uuid.UUID | None:
    """取默认机构 id（`organizations.is_default = 1`）。

    为什么不在代码里写死那个 UUID：迁移 `0053` 的常量是"迁移期的事实"，
    而这里要的是"运行期的当前默认机构"——将来换了默认机构，这里要跟着换，
    写死会让新用户落到一个已经不该用的机构里。

    查不到时返回 None（而不是抛错）：注册是用户的第一触点，
    因为"默认机构没配"而注册失败，比落一个空机构更糟。空机构由
    `test_org_isolation.py::test_user_without_org_sees_nothing` 说明后果。
    """
    return db.execute(
        select(Organization.id).where(Organization.is_default.is_(True)).limit(1)
    ).scalar_one_or_none()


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
    # 注册限流（2026-12-21，全面检查 P2-4）：公开接口按来源 IP 限制成功提交数。
    # 与登录限流同款响应（429 + Retry-After + body 秒数），前端无需特殊处理。
    try:
        check_register_allowed(db, request=request)
    except LoginLocked as locked:
        raise ApiError(
            429,
            "REGISTER_RATE_LIMITED",
            locked.reason,
            detail={"retry_after_seconds": locked.retry_after_seconds},
            headers={"Retry-After": str(locked.retry_after_seconds)},
        ) from None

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
        # 落到默认机构（M3）。**必须给** —— 没有机构的用户在
        # `org_scope.org_condition` 里拿到恒假条件，注册完登录进来什么都看不到，
        # 而审核员也看不出他"属于哪所学校"。
        # 多机构上线后这里要改成「按邀请码 / 域名解析机构」，见 `已知限制.md`。
        org_id=_default_org_id(db),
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
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """登录。未通过审核的账号一律拒绝，并记录审计。

    ## 限流（R14，2026-12-03）

    演示账号密码写在 README 里、仓库是公开的，必须挡住暴力破解。

    **检查顺序不能反**：限流要在 `verify_password` **之前**。
    bcrypt 验密约 100ms，不验只要 1ms —— 先验密再限流，
    攻击者能用响应时间判断「这个邮箱存在且有密码可试」，
    限流就只挡住了速度、没挡住信息泄露。

    触发限流时返回 429 + `Retry-After`，前端按秒数展示倒计时。
    """
    # ---- 限流：超限直接拦，不进入验密 ----
    try:
        check_login_allowed(db, email=payload.email, request=request)
    except LoginLocked as locked:
        record_audit(
            db,
            action=AuditAction.login_blocked,
            result=AuditResult.denied,
            actor_email=payload.email,
            reason=locked.reason,
            detail={"retry_after_seconds": locked.retry_after_seconds},
            request=request,
        )
        raise ApiError(
            429,
            "LOGIN_RATE_LIMITED",
            locked.reason,
            # 秒数要**同时**放进响应头与 body：
            #   头 → 网关 / SDK 的自动重试读它（标准位置）
            #   body → 前端倒计时读它（有些反向代理会剥掉未知响应头）
            detail={"retry_after_seconds": locked.retry_after_seconds},
            headers={"Retry-After": str(locked.retry_after_seconds)},
        ) from None

    user = db.scalar(select(User).where(User.email == payload.email))

    # 账号不存在与密码错误返回同一提示，避免账号枚举
    if user is None or not verify_password(payload.password, user.hashed_password):
        # ⚠️ 顺序：先写审计（提交），再算剩余次数。
        # 反过来的话这次失败还没落库，hint 会少算一次 ——
        # 用户看到「还可尝试 2 次」，实际只剩 1 次。
        record_audit(
            db,
            action=AuditAction.login_failed,
            result=AuditResult.failure,
            actor_email=payload.email,
            reason="邮箱或密码错误",
            request=request,
        )
        hint = failure_hint(db, email=payload.email, request=request)
        raise ApiError(
            401,
            "INVALID_CREDENTIALS",
            f"邮箱或密码错误。{hint}" if hint else "邮箱或密码错误",
        )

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
