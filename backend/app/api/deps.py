"""通用依赖：当前用户解析与角色校验（RBAC）。

设计要点：
- 令牌只携带用户 id，角色与状态每次请求从数据库读取 → 管理员改权限/停用账号立即生效；
- 角色不足时先写审计日志（result=denied）再抛 403，满足「越权访问必须拦截并审计」。
"""

import uuid

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.audit import AuditAction, AuditResult
from app.models.user import User, UserRole, UserStatus
from app.services.audit import record_audit

_bearer = HTTPBearer(auto_error=False, description="访问令牌，格式：Bearer <token>")


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    """解析并校验当前登录用户。"""
    if credentials is None or not credentials.credentials:
        raise ApiError(401, "UNAUTHENTICATED", "请先登录")

    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.ExpiredSignatureError:
        raise ApiError(401, "TOKEN_EXPIRED", "登录已过期，请重新登录") from None
    except jwt.InvalidTokenError:
        raise ApiError(401, "TOKEN_INVALID", "登录凭证无效，请重新登录") from None

    try:
        user_id = uuid.UUID(str(payload.get("sub")))
    except (TypeError, ValueError):
        raise ApiError(401, "TOKEN_INVALID", "登录凭证无效，请重新登录") from None

    user = db.get(User, user_id)
    if user is None:
        raise ApiError(401, "USER_NOT_FOUND", "账号不存在或已被移除")

    if user.status != UserStatus.approved.value:
        record_audit(
            db,
            action=AuditAction.login_blocked,
            result=AuditResult.denied,
            actor_email=user.email,
            target_type="user",
            target_id=user.id,
            reason=f"账号状态为 {user.status}",
            request=request,
        )
        raise ApiError(403, "ACCOUNT_NOT_APPROVED", "账号未通过审核或已被停用，无法访问")

    return user


def require_roles(*roles: UserRole):
    """生成角色校验依赖；只有命中允许角色才放行。"""
    allowed = {role.value for role in roles}

    def dependency(
        request: Request,
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        if current_user.role not in allowed:
            record_audit(
                db,
                action=AuditAction.permission_denied,
                result=AuditResult.denied,
                actor=current_user,
                target_type="endpoint",
                target_id=request.url.path,
                reason=f"需要角色 {'/'.join(sorted(allowed))}，当前角色 {current_user.role}",
                detail={"method": request.method, "path": request.url.path},
                request=request,
            )
            raise ApiError(403, "PERMISSION_DENIED", "无权访问该资源")
        return current_user

    return dependency


# 管理员专用依赖
require_admin = require_roles(UserRole.admin)
