"""审计日志写入服务（NFR4）。

约定：
- 审计写入内部自行提交事务，保证即使后续请求失败（如抛出 403）记录也不丢失；
- 审计写入失败只记日志、不影响主流程，避免审计组件成为可用性单点；
- 操作者信息（actor_id / actor_email）与来源 IP、UA 一并落库以便追溯。
"""

import logging

from fastapi import Request
from sqlalchemy.orm import Session

from app.models.audit import AuditAction, AuditLog, AuditResult
from app.models.user import User

logger = logging.getLogger(__name__)


def _client_ip(request: Request | None) -> str | None:
    """提取客户端 IP。优先信任反向代理透传的头，其次取直连地址。"""
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.client.host if request.client else None


def record_audit(
    db: Session,
    *,
    action: AuditAction | str,
    result: AuditResult | str = AuditResult.success,
    actor: User | None = None,
    actor_email: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    reason: str | None = None,
    detail: dict | None = None,
    request: Request | None = None,
) -> None:
    """写入一条审计日志（失败不抛出）。"""
    user_agent: str | None = None
    if request is not None:
        user_agent = (request.headers.get("user-agent") or "")[:255] or None

    entry = AuditLog(
        actor_id=actor.id if actor else None,
        actor_email=actor.email if actor else actor_email,
        action=action.value if isinstance(action, AuditAction) else action,
        result=result.value if isinstance(result, AuditResult) else result,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        reason=reason,
        detail=detail,
        ip_address=_client_ip(request),
        user_agent=user_agent,
    )
    try:
        db.add(entry)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - 审计失败不得影响主流程
        logger.error("审计日志写入失败：action=%s error=%s", entry.action, exc)
        try:
            db.rollback()
        except Exception:
            logger.exception("审计日志回滚失败")
