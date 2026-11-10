"""注册 / 登录 / 当前用户 的验收用例，对应 FR1.6（会员机制与审核）。"""

from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.user import User, UserStatus

REGISTER_URL = "/api/v1/auth/register"
LOGIN_URL = "/api/v1/auth/login"

VALID_PAYLOAD = {
    "email": "NewUser@IMUT.edu.cn",
    "username": "newuser",
    "password": "Passw0rd123",
    "full_name": "新同学",
}


def _audit_actions(db) -> list[str]:
    db.expire_all()
    return [row.action for row in db.scalars(select(AuditLog).order_by(AuditLog.created_at)).all()]


def test_register_creates_pending_user_without_password_leak(client, db) -> None:
    """注册后账号处于待审核状态，响应体不得包含密码或密码哈希。"""
    resp = client.post(REGISTER_URL, json=VALID_PAYLOAD)

    assert resp.status_code == 201
    body = resp.json()
    assert body["user"]["status"] == "pending"
    assert body["user"]["role"] == "member"
    assert "审核" in body["message"]
    # 响应体不得泄露密码哈希或明文密码
    assert "hashed_password" not in body["user"]
    assert VALID_PAYLOAD["password"] not in resp.text

    stored = db.scalar(select(User).where(User.email == "newuser@imut.edu.cn"))
    assert stored is not None
    # 邮箱被归一化为小写
    assert stored.email == "newuser@imut.edu.cn"
    # 数据库中是 Argon2id 哈希，而非明文
    assert stored.hashed_password.startswith("$argon2id$")
    assert VALID_PAYLOAD["password"] not in stored.hashed_password

    assert "user.register" in _audit_actions(db)


def test_register_rejects_duplicate_email(client) -> None:
    """重复邮箱必须被拒绝。"""
    client.post(REGISTER_URL, json=VALID_PAYLOAD)
    resp = client.post(REGISTER_URL, json={**VALID_PAYLOAD, "username": "another"})

    assert resp.status_code == 409
    assert resp.json()["code"] == "EMAIL_ALREADY_REGISTERED"


def test_register_rejects_weak_password(client) -> None:
    """弱口令必须被拒绝，并走统一校验错误格式。"""
    resp = client.post(
        REGISTER_URL,
        json={**VALID_PAYLOAD, "email": "weak@imut.edu.cn", "password": "12345678"},
    )

    assert resp.status_code == 422
    body = resp.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert any(item["field"] == "password" for item in body["detail"]["fields"])


def test_pending_user_cannot_login(client, db, make_user) -> None:
    """未审核账号无法登录 —— 禁止绕过管理员审核。"""
    make_user(email="pending@imut.edu.cn", status=UserStatus.pending)

    resp = client.post(
        LOGIN_URL, json={"email": "pending@imut.edu.cn", "password": "Passw0rd123"}
    )

    assert resp.status_code == 403
    assert resp.json()["code"] == "ACCOUNT_NOT_APPROVED"
    assert "auth.login.blocked" in _audit_actions(db)


def test_rejected_user_cannot_login(client, make_user) -> None:
    """被驳回的账号同样无法登录。"""
    make_user(email="rejected@imut.edu.cn", status=UserStatus.rejected)

    resp = client.post(
        LOGIN_URL, json={"email": "rejected@imut.edu.cn", "password": "Passw0rd123"}
    )

    assert resp.status_code == 403


def test_login_success_returns_token_and_records_audit(client, db, make_user) -> None:
    """审核通过的账号可登录，返回令牌并记录登录成功审计。"""
    make_user(email="ok@imut.edu.cn")

    resp = client.post(LOGIN_URL, json={"email": "ok@imut.edu.cn", "password": "Passw0rd123"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert body["expires_in"] > 0
    assert body["user"]["email"] == "ok@imut.edu.cn"

    # 令牌可用，且登录时间被更新
    me = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["email"] == "ok@imut.edu.cn"

    stored = db.scalar(select(User).where(User.email == "ok@imut.edu.cn"))
    assert stored.last_login_at is not None
    assert "auth.login.success" in _audit_actions(db)


def test_login_wrong_password_returns_generic_error(client, db, make_user) -> None:
    """密码错误与账号不存在返回同一提示（防账号枚举），并记录失败审计。"""
    make_user(email="real@imut.edu.cn")

    wrong_pwd = client.post(
        LOGIN_URL, json={"email": "real@imut.edu.cn", "password": "WrongPass123"}
    )
    no_such_user = client.post(
        LOGIN_URL, json={"email": "ghost@imut.edu.cn", "password": "Passw0rd123"}
    )

    assert wrong_pwd.status_code == no_such_user.status_code == 401
    assert wrong_pwd.json() == no_such_user.json()
    assert wrong_pwd.json()["code"] == "INVALID_CREDENTIALS"
    assert _audit_actions(db).count("auth.login.failed") == 2


def test_me_requires_token(client) -> None:
    """未携带令牌访问受保护接口必须 401。"""
    resp = client.get("/api/v1/auth/me")

    assert resp.status_code == 401
    assert resp.json()["code"] == "UNAUTHENTICATED"


def test_me_rejects_invalid_token(client) -> None:
    """伪造令牌必须被拒绝。"""
    resp = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-real-token"})

    assert resp.status_code == 401
    assert resp.json()["code"] == "TOKEN_INVALID"
