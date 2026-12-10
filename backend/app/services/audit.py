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
    """提取客户端 IP。**只信任 `X-Real-IP`，不读 `X-Forwarded-For`。**

    ## 为什么不能取 XFF 第一段（2026-12-10 验收实测的漏洞）

    原来的实现是：

        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()

    而两个 nginx 配置都用

        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;

    `$proxy_add_x_forwarded_for` 的语义是**在客户端传来的值后面追加真实 IP**。
    所以客户端自己发一个 `X-Forwarded-For: 203.0.113.99`，
    到达后端时这个头就是 `203.0.113.99, <真实IP>` ——
    取第一段正好拿到**伪造值**。

    实测（本机 127.0.0.1 直连，发伪造成 203.0.113.99 的头登录失败一次）：

        audit_logs.ip_address = 203.0.113.99     ← 伪造值被原样落库

    影响有两层：

    1. **审计日志的 IP 不可信** —— 而它是追溯攻击来源的唯一凭据；
    2. **IP 维度登录限流可绕过** —— `login_guard` 也是调这个函数，
       攻击者每次换一个假 IP 就能无限尝试（账号维度限流仍在，但少了一层）。

    ## 现在的判据

    优先 `X-Real-IP`：nginx 用 `$remote_addr` **覆盖**设置它，
    客户端伪造的值会被直接顶掉，不可污染。

    只有在没有 `X-Real-IP` 时才退到 `XFF`，且取**最后一段** ——
    那是可信代理追加的那个，前面的是客户端自己写的。

    最后退到 `request.client.host`（直连场景）。

    ## 已知边界

    如果部署时**没有**反向代理、客户端直连后端，那么它可以任意设置
    `X-Real-IP`。这种情况下限流与审计都不可信。生产必须让后端只监听
    回环地址（`deploy_server.sh` 已按 `127.0.0.1:8010` 部署）、由 nginx 转发。
    """
    if request is None:
        return None

    # ① 反向代理覆盖写入的头，最可信
    real = request.headers.get("x-real-ip")
    if real and real.strip():
        return real.strip()

    # ② 退路：XFF 取最后一段（可信代理追加的那个），不是第一段
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]

    # ③ 直连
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
