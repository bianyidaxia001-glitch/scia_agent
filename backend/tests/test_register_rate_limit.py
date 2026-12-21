"""注册申请限流（2026-12-21，全面检查 P2-4）。

`POST /auth/register` 是公开接口：不登录也能调，且不受配额中间件管
（那层按登录用户计数）。没有闸的时候，脚本可以批量提交 pending 账号，
把管理员审核列表灌满。

本组用例钉死四件事：
1. 第 N+1 次被拒（`>=` 不是 `>`），且 429 带 `Retry-After` + body 秒数；
2. 被拒的请求不写用户、不写审计（否则越拒越锁）；
3. 按 IP 计数：换个来源不共享计数；
4. 阈值配 0 表示关闭（压测/排障）。
"""

from sqlalchemy import select

from app.core.config import get_settings
from app.models.audit import AuditAction, AuditLog
from app.models.user import User

REGISTER_URL = "/api/v1/auth/register"


def _payload(i: int) -> dict:
    return {
        "email": f"reg{i}@imut.edu.cn",
        "username": f"reguser{i}",
        "password": "Passw0rd123",
        "full_name": f"注册测试{i}",
    }


def _user_count(db) -> int:
    db.expire_all()
    return len(db.scalars(select(User)).all())


def _register_audit_count(db) -> int:
    db.expire_all()
    return len(
        db.scalars(
            select(AuditLog).where(AuditLog.action == AuditAction.user_register.value)
        ).all()
    )


def test_register_limited_after_threshold(client, db, monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "REGISTER_MAX_PER_IP", 3)
    monkeypatch.setattr(settings, "REGISTER_WINDOW_MINUTES", 60)

    for i in range(3):
        resp = client.post(REGISTER_URL, json=_payload(i))
        assert resp.status_code == 201, f"第 {i + 1} 次不该被拦：{resp.text}"

    before_users = _user_count(db)
    before_audits = _register_audit_count(db)

    blocked = client.post(REGISTER_URL, json=_payload(3))
    assert blocked.status_code == 429
    body = blocked.json()
    assert body["code"] == "REGISTER_RATE_LIMITED"
    assert "频繁" in body["message"]

    # 不要「有报错就行」：被拒这次不能留下半条记录
    assert _user_count(db) == before_users, "被限流的注册不该写入用户"
    assert _register_audit_count(db) == before_audits, "被拒的请求不该写 user.register 审计"


def test_429_carries_retry_after_header_and_detail(client, monkeypatch) -> None:
    """与登录限流同款：头 + body 两处都给秒数，前端倒计时与网关重试才对得上。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "REGISTER_MAX_PER_IP", 1)
    monkeypatch.setattr(settings, "REGISTER_WINDOW_MINUTES", 60)

    assert client.post(REGISTER_URL, json=_payload(0)).status_code == 201
    resp = client.post(REGISTER_URL, json=_payload(1))
    assert resp.status_code == 429

    retry_after = resp.headers.get("retry-after")
    assert retry_after is not None, "缺少 Retry-After 响应头"
    assert 0 < int(retry_after) <= 60 * 60
    detail = resp.json().get("detail") or {}
    assert detail.get("retry_after_seconds") == int(retry_after)


def test_limit_is_counted_per_ip(client, monkeypatch) -> None:
    """A 来源被限流不波及 B 来源（同一出口 NAT 的邻居不该被连坐，按 IP 独立计数）。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "REGISTER_MAX_PER_IP", 1)
    monkeypatch.setattr(settings, "REGISTER_WINDOW_MINUTES", 60)

    a_headers = {"X-Real-IP": "203.0.113.10"}
    b_headers = {"X-Real-IP": "203.0.113.20"}
    assert client.post(REGISTER_URL, json=_payload(0), headers=a_headers).status_code == 201
    assert client.post(REGISTER_URL, json=_payload(1), headers=a_headers).status_code == 429
    # 另一个来源照常可以注册
    assert client.post(REGISTER_URL, json=_payload(2), headers=b_headers).status_code == 201


def test_threshold_zero_disables_the_check(client, monkeypatch) -> None:
    """阈值配 0 表示关闭 —— 压测与排障要用，不能当成「一次都不许」。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "REGISTER_MAX_PER_IP", 0)
    for i in range(4):
        resp = client.post(REGISTER_URL, json=_payload(i))
        assert resp.status_code == 201, f"阈值 0 时第 {i + 1} 次不该被拦：{resp.text}"
