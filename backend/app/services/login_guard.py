"""登录失败限流（R14，2026-12-03）。

## 为什么需要它

`admin@imut.edu.cn / Scia2026demo` 这组演示账号密码**写在 README 里**，
仓库是公开的。任何人拿到部署地址就能对着它试密码 ——
而原来的 `/auth/login` 没有任何失败次数限制，只在出错时写一条审计。

这正是 `docs/risk-register.md` 的 R14：
「未做失败次数限制与验证码，存在撞库/暴力破解风险」。

## 为什么用审计表计数，而不是新建表 / Redis / 内存字典

| 方案 | 问题 |
|---|---|
| 内存字典 | 进程重启即清零；多 worker 各算各的，实际阈值 × N |
| Redis | 本项目 Redis **默认关闭**（`REDIS_ENABLED` 默认 false），演示环境没有 |
| 新建 attempts 表 | 要多一个迁移，且与 `audit_logs` 信息大量重复 |
| **审计表** | ✅ 已有 `action` / `created_at` 索引；**只追加**原则天然适配计数；重启不丢；无新迁移 |

`auth.login.failed` 本来就每条都记了 `actor_email` 和 `ip_address`，
等于已经有一份现成的失败流水，只需要按时间窗聚合。

代价是每次登录多一次 COUNT 查询 —— 有索引、数据量小，可接受。

## 为什么账号和 IP 分开计数、阈值不同

合并成一条 `email = x OR ip = y` 会出一个反效果：
学校/公司出口 IP 是共享的（NAT），一个人狂试密码会把**整个出口**的人锁在门外。

所以两个维度独立判定，且 IP 的阈值更高：

| 维度 | 默认阈值 | 锁定时长 | 防的是 |
|---|---|---|---|
| 账号 | 5 次 / 15 分钟 | 15 分钟 | 针对某个账号的定向爆破 |
| IP | 20 次 / 15 分钟 | 15 分钟 | 同一来源换账号撞库（撞库喷洒） |

IP 阈值取账号的 4 倍，是「共享出口仍有 4 个人可同时打错一次」的余量。

## 为什么没有验证码

验证码要引入图形库与前端组件，而且对 API 调用无效（攻击者直接打接口）。
限流是更根本的那一层。验证码留作「阈值内但可疑」时的第二道，不在本轮。
"""

import logging
from datetime import UTC, datetime, timedelta

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.audit import AuditAction, AuditLog
from app.services.audit import _client_ip

logger = logging.getLogger(__name__)


def _count_failures(
    db: Session,
    *,
    since: datetime,
    email: str | None = None,
    ip: str | None = None,
) -> int:
    """统计时间窗内的失败次数。

    `email` 与 `ip` 二选一（调用方分别查），**不要**合成 OR ——
    合成会把「同一出口 IP 的其他人」算进某个账号的次数里。
    """
    stmt = select(func.count()).select_from(AuditLog).where(
        AuditLog.action == AuditAction.login_failed.value,
        AuditLog.created_at >= since,
    )
    if email is not None:
        stmt = stmt.where(AuditLog.actor_email == email)
    elif ip is not None:
        stmt = stmt.where(AuditLog.ip_address == ip)
    else:  # pragma: no cover - 调用方保证至少给一个
        return 0
    return int(db.scalar(stmt) or 0)


def _latest_failure_at(
    db: Session, *, since: datetime, email: str | None = None, ip: str | None = None
) -> datetime | None:
    """窗口内最后一次失败的时间，用来算「还要等多久」。"""
    stmt = select(func.max(AuditLog.created_at)).where(
        AuditLog.action == AuditAction.login_failed.value,
        AuditLog.created_at >= since,
    )
    if email is not None:
        stmt = stmt.where(AuditLog.actor_email == email)
    elif ip is not None:
        stmt = stmt.where(AuditLog.ip_address == ip)
    else:  # pragma: no cover
        return None
    return db.scalar(stmt)


def _as_utc(value: datetime | None) -> datetime | None:
    """SQLite 读回来的 `DateTime(timezone=True)` 可能丢时区，补成 UTC。

    不补的话 `now(UTC) - naive_dt` 会抛
    `TypeError: can't subtract offset-naive and offset-aware datetimes`。
    SQLite 在 SQLAlchemy 里存的是 ISO 字符串，读回来是 naive —— 这是本项目
    既有踩坑点（见 AGENTS.md 关于 `sa.Uuid` 在 SQLite 的同类问题）。
    """
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


class LoginLocked(Exception):
    """登录被限流拦截。

    用异常而不是返回元组：`login()` 里失败分支已经靠 `raise ApiError` 短路，
    这里保持一致，调用方不用记「返回值要不要判」。
    """

    def __init__(self, retry_after_seconds: int, reason: str) -> None:
        super().__init__(reason)
        self.retry_after_seconds = retry_after_seconds
        self.reason = reason


def check_login_allowed(db: Session, *, email: str, request: Request | None) -> None:
    """在验证密码**之前**调用。超限则抛 `LoginLocked`。

    必须在验密之前：否则攻击者能用「响应时间差」判断密码对不对
    （验密要跑一次 bcrypt，约 100ms；不验只要 1ms）。
    """
    settings = get_settings()
    window = timedelta(minutes=settings.LOGIN_FAILURE_WINDOW_MINUTES)
    since = datetime.now(UTC) - window
    ip = _client_ip(request)

    # ---- 维度一：账号 ----
    account_limit = settings.LOGIN_MAX_FAILURES
    if account_limit > 0:
        n = _count_failures(db, since=since, email=email)
        if n >= account_limit:
            last = _as_utc(_latest_failure_at(db, since=since, email=email))
            retry = _retry_after(last, window)
            logger.warning("账号 %s 登录失败 %d 次，已限流 %ds", email, n, retry)
            raise LoginLocked(
                retry,
                f"该账号连续 {n} 次登录失败，已临时锁定，请 {max(1, retry // 60)} 分钟后再试",
            )

    # ---- 维度二：IP ----
    ip_limit = settings.LOGIN_MAX_FAILURES_PER_IP
    if ip_limit > 0 and ip:
        n = _count_failures(db, since=since, ip=ip)
        if n >= ip_limit:
            last = _as_utc(_latest_failure_at(db, since=since, ip=ip))
            retry = _retry_after(last, window)
            logger.warning("IP %s 登录失败 %d 次，已限流 %ds", ip, n, retry)
            raise LoginLocked(
                retry,
                f"该来源连续 {n} 次登录失败，已临时限制，请 {max(1, retry // 60)} 分钟后再试",
            )


def _count_registrations(db: Session, *, since: datetime, ip: str) -> int:
    """窗口内该 IP **成功提交**的注册申请数（`user.register` 审计条数）。"""
    return int(
        db.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == AuditAction.user_register.value,
                AuditLog.created_at >= since,
                AuditLog.ip_address == ip,
            )
        )
        or 0
    )


def _earliest_registration_at(
    db: Session, *, since: datetime, ip: str
) -> datetime | None:
    """窗口内该 IP 最早一条注册申请的时间（解锁时刻 = 它 + 窗口）。"""
    return db.scalar(
        select(func.min(AuditLog.created_at)).where(
            AuditLog.action == AuditAction.user_register.value,
            AuditLog.created_at >= since,
            AuditLog.ip_address == ip,
        )
    )


def check_register_allowed(db: Session, *, request: Request | None) -> None:
    """注册申请的 IP 限流（2026-12-21，全面检查 P2-4）。超限则抛 `LoginLocked`。

    `POST /auth/register` 是公开接口，不受配额中间件管（那里按登录用户计数）；
    没有这道闸时，脚本可以批量提交 pending 账号把会员审核列表灌满。

    与登录限流共用数据源（`audit_logs`）与异常类型：
    - 只统计**成功提交**的 `user.register` 记录 —— 被拒的请求不写审计，
      所以不会「越拒越锁」；
    - 解锁时刻 = 窗口内**最早**一条成功提交 + 窗口（不是最后一条），
      否则持续尝试会让窗口无限后移、永远解不开。
    """
    settings = get_settings()
    limit = settings.REGISTER_MAX_PER_IP
    if limit <= 0:
        return
    ip = _client_ip(request)
    if not ip:
        return
    window = timedelta(minutes=settings.REGISTER_WINDOW_MINUTES)
    since = datetime.now(UTC) - window
    n = _count_registrations(db, since=since, ip=ip)
    if n < limit:
        return
    earliest = _as_utc(_earliest_registration_at(db, since=since, ip=ip))
    if earliest is None:  # pragma: no cover - 有计数就一定有最早一条
        retry = int(window.total_seconds())
    else:
        retry = max(1, int((earliest + window - datetime.now(UTC)).total_seconds()))
    logger.warning("IP %s 一小时内提交注册申请 %d 次，已限流 %ds", ip, n, retry)
    raise LoginLocked(
        retry, f"该来源注册申请过于频繁，请 {max(1, retry // 60)} 分钟后再试"
    )


def _retry_after(last_failure: datetime | None, window: timedelta) -> int:
    """还要等多少秒。窗口内最后一次失败 + 窗口 = 解锁时刻。"""
    if last_failure is None:  # pragma: no cover - 有计数就一定有最近一条
        return int(window.total_seconds())
    unlock_at = last_failure + window
    remaining = (unlock_at - datetime.now(UTC)).total_seconds()
    return max(1, int(remaining))


def failure_hint(db: Session, *, email: str, request: Request | None) -> str | None:
    """还剩几次就锁定 —— 只在**接近**阈值时提示一次。

    目的不是给攻击者报数（攻击者本来就能自己数），而是避免正常用户
    莫名其妙被锁：连着打错 3 次时提醒一句「再错 2 次要锁 15 分钟」，
    比第 6 次直接返回 429 友好得多。
    """
    settings = get_settings()
    if settings.LOGIN_MAX_FAILURES <= 0:
        return None
    since = datetime.now(UTC) - timedelta(minutes=settings.LOGIN_FAILURE_WINDOW_MINUTES)
    n = _count_failures(db, since=since, email=email)
    remaining = settings.LOGIN_MAX_FAILURES - n
    if 0 < remaining <= 2:
        return f"还可尝试 {remaining} 次，超出后账号将临时锁定 {settings.LOGIN_FAILURE_WINDOW_MINUTES} 分钟"
    return None
