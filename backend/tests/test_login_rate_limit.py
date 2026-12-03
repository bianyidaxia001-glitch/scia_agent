"""登录失败限流（R14，2026-12-03）。

对应 `docs/risk-register.md` R14：
「未做失败次数限制与验证码，存在撞库/暴力破解风险」。

这些用例的核心断言是**第 N+1 次被拒**，不是「有报错就行」——
阈值差一的情况最容易写错（`>=` 写成 `>` 就变成第 6 次才拦）。
"""

from sqlalchemy import select

from app.models.audit import AuditAction, AuditLog
from app.models.user import User

LOGIN_URL = "/api/v1/auth/login"
RIGHT = {"email": "admin@imut.edu.cn", "password": "Scia2026demo"}
WRONG_PW = {"email": "admin@imut.edu.cn", "password": "wrong-password"}


def _failed_count(db) -> int:
    db.expire_all()
    return len(
        db.scalars(
            select(AuditLog).where(AuditLog.action == AuditAction.login_failed.value)
        ).all()
    )


def _blocked_count(db) -> int:
    db.expire_all()
    return len(
        db.scalars(
            select(AuditLog).where(AuditLog.action == AuditAction.login_blocked.value)
        ).all()
    )


def test_wrong_password_still_401_before_threshold(client) -> None:
    """前 4 次（阈值 5）是普通 401，不该提前锁。"""
    for i in range(4):
        resp = client.post(LOGIN_URL, json=WRONG_PW)
        assert resp.status_code == 401, f"第 {i + 1} 次不该被锁"
        assert resp.json()["code"] == "INVALID_CREDENTIALS"


def test_locks_on_the_fifth_failure(client, db) -> None:
    """第 5 次失败后，**第 6 次**开始返回 429。

    注意断的是「第 6 次」—— 第 5 次本身仍要返回 401（它的失败是这次才记下的）。
    `>=` 与 `>` 的差别就体现在这里。
    """
    for _ in range(5):
        assert client.post(LOGIN_URL, json=WRONG_PW).status_code == 401
    assert _failed_count(db) == 5

    resp = client.post(LOGIN_URL, json=WRONG_PW)
    assert resp.status_code == 429
    assert resp.json()["code"] == "LOGIN_RATE_LIMITED"


def test_locked_user_cannot_login_even_with_right_password(client) -> None:
    """锁定期间**正确密码也进不去** —— 否则限流只挡了猜错，没挡猜对。"""
    for _ in range(5):
        client.post(LOGIN_URL, json=WRONG_PW)

    resp = client.post(LOGIN_URL, json=RIGHT)
    assert resp.status_code == 429
    assert "锁定" in resp.json()["message"] or "限制" in resp.json()["message"]


def test_429_carries_retry_after_header_and_detail(client) -> None:
    """429 必须带 `Retry-After`（RFC 9110）与 body 里的秒数。

    前端靠它显示倒计时；网关靠它决定是否透传。少任何一个都会出现
    「提示要等 15 分钟，但用户不知道还要等多久」。
    """
    for _ in range(5):
        client.post(LOGIN_URL, json=WRONG_PW)

    resp = client.post(LOGIN_URL, json=RIGHT)
    assert resp.status_code == 429
    retry_after = resp.headers.get("retry-after")
    assert retry_after is not None, "缺少 Retry-After 响应头"
    assert 0 < int(retry_after) <= 15 * 60

    detail = resp.json().get("detail") or {}
    assert detail.get("retry_after_seconds") == int(retry_after)
    # 两处必须一致，否则前端倒计时与网关重试时间会打架


def test_blocked_attempt_is_audited(client, db) -> None:
    """每次被限流拦截都要留审计，否则事后查不出「谁在被爆破」。"""
    for _ in range(5):
        client.post(LOGIN_URL, json=WRONG_PW)
    before = _blocked_count(db)

    client.post(LOGIN_URL, json=RIGHT)
    client.post(LOGIN_URL, json=RIGHT)

    assert _blocked_count(db) == before + 2
    db.expire_all()
    last = db.scalars(
        select(AuditLog)
        .where(AuditLog.action == AuditAction.login_blocked.value)
        .order_by(AuditLog.created_at.desc())
    ).first()
    assert last is not None
    assert last.result == "denied"
    assert last.actor_email == "admin@imut.edu.cn"


def test_hint_appears_two_tries_before_lock(client) -> None:
    """还剩 1~2 次时给提示，避免正常用户莫名其妙被锁。

    提示里必须能读到「还能试几次」—— 只说「密码错误」的话，
    用户会以为是自己记错了，反复试到被锁。
    """
    for _ in range(3):
        client.post(LOGIN_URL, json=WRONG_PW)

    resp = client.post(LOGIN_URL, json=WRONG_PW)
    msg = resp.json()["message"]
    assert "还可尝试" in msg, f"第 4 次失败后应有剩余次数提示，实际：{msg}"
    assert "1 次" in msg  # 阈值 5，已错 4 次 → 还剩 1


def test_two_different_accounts_do_not_share_counter(client, db) -> None:
    """A 账号被锁不该波及 B 账号。

    用 `actor_email` 维度计数而不是全局计数 —— 全局计数会让一个攻击者
    拖垮全站登录。
    """
    other = User(
        email="other@imut.edu.cn",
        username="otheruser",
        full_name="另一个人",
        hashed_password="$2b$12$" + "x" * 53,  # 不参与验密，只要存在即可
        role="member",
        status="approved",
    )
    db.add(other)
    db.commit()

    for _ in range(5):
        client.post(LOGIN_URL, json=WRONG_PW)

    # admin 被锁
    assert client.post(LOGIN_URL, json=RIGHT).status_code == 429
    # 另一个账号不受影响（会返回 401 因为密码是假的，但不是 429）
    resp = client.post(
        LOGIN_URL, json={"email": "other@imut.edu.cn", "password": "whatever"}
    )
    assert resp.status_code == 401


def test_threshold_zero_disables_the_check(client, db, monkeypatch) -> None:
    """阈值配成 0 表示关闭 —— 压测与排障要用。

    如果 0 被当成「一次都不许」，排障时会以为功能坏了。
    """
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "LOGIN_MAX_FAILURES", 0)
    monkeypatch.setattr(settings, "LOGIN_MAX_FAILURES_PER_IP", 0)

    for _ in range(10):
        assert client.post(LOGIN_URL, json=WRONG_PW).status_code == 401
