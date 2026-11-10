"""管理员审核与权限隔离的验收用例，对应 FR1.6 / FR2.4 / NFR4。

覆盖点：
- 审核队列、通过（可授予角色）、驳回（必须填原因）；
- 非管理员访问管理员接口一律 403 且写入审计（越权必须拦截并审计）；
- 权限/状态变更后旧令牌立即失效；
- 审计日志只读，不提供修改与删除。
"""

import uuid

from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.user import User, UserRole, UserStatus

REGISTER_URL = "/api/v1/auth/register"
LOGIN_URL = "/api/v1/auth/login"
ADMIN_USERS = "/api/v1/admin/users"


def _actions(db) -> list[str]:
    db.expire_all()
    return [row.action for row in db.scalars(select(AuditLog).order_by(AuditLog.created_at)).all()]


def _register(client, email="candidate@imut.edu.cn", username="candidate") -> str:
    resp = client.post(
        REGISTER_URL,
        json={
            "email": email,
            "username": username,
            "password": "Passw0rd123",
            "full_name": "申请人",
        },
    )
    assert resp.status_code == 201
    return resp.json()["user"]["id"]


def test_admin_sees_pending_queue_and_approves(client, db, make_user, bearer) -> None:
    """管理员可查看待审核队列并审核通过；通过后该用户即可登录（FR1.6）。"""
    make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    admin = db.scalar(select(User).where(User.email == "admin@imut.edu.cn"))
    headers = bearer(admin)

    user_id = _register(client)

    queue = client.get(f"{ADMIN_USERS}?status=pending", headers=headers)
    assert queue.status_code == 200
    body = queue.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == user_id

    approved = client.post(
        f"{ADMIN_USERS}/{user_id}/approve",
        headers=headers,
        json={"role": "member", "reason": "课题组新成员"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["role"] == "member"

    # 审核通过后可登录
    login = client.post(
        LOGIN_URL, json={"email": "candidate@imut.edu.cn", "password": "Passw0rd123"}
    )
    assert login.status_code == 200

    assert "user.approve" in _actions(db)


def test_approve_can_grant_admin_role(client, db, make_user, bearer) -> None:
    """通过审核时可授予管理员角色。"""
    make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    admin = db.scalar(select(User).where(User.email == "admin@imut.edu.cn"))
    user_id = _register(client, email="second-admin@imut.edu.cn", username="secondadmin")

    resp = client.post(
        f"{ADMIN_USERS}/{user_id}/approve",
        headers=bearer(admin),
        json={"role": "admin"},
    )

    assert resp.status_code == 200
    assert resp.json()["role"] == "admin"


def test_approve_is_idempotent_guarded(client, db, make_user, bearer) -> None:
    """重复审核通过必须被拒绝，避免状态被反复改写。"""
    make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    admin = db.scalar(select(User).where(User.email == "admin@imut.edu.cn"))
    user_id = _register(client)
    headers = bearer(admin)

    client.post(f"{ADMIN_USERS}/{user_id}/approve", headers=headers, json={})
    again = client.post(f"{ADMIN_USERS}/{user_id}/approve", headers=headers, json={})

    assert again.status_code == 409
    assert again.json()["code"] == "ALREADY_APPROVED"


def test_reject_requires_reason(client, db, make_user, bearer) -> None:
    """驳回必须填写原因，且驳回后无法登录。"""
    make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    admin = db.scalar(select(User).where(User.email == "admin@imut.edu.cn"))
    user_id = _register(client)
    headers = bearer(admin)

    no_reason = client.post(f"{ADMIN_USERS}/{user_id}/reject", headers=headers, json={})
    assert no_reason.status_code == 422
    assert no_reason.json()["code"] == "REASON_REQUIRED"

    rejected = client.post(
        f"{ADMIN_USERS}/{user_id}/reject", headers=headers, json={"reason": "非本课题组人员"}
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    login = client.post(
        LOGIN_URL, json={"email": "candidate@imut.edu.cn", "password": "Passw0rd123"}
    )
    assert login.status_code == 403
    assert "user.reject" in _actions(db)


def test_member_cannot_access_admin_api_and_is_audited(client, db, make_user, bearer) -> None:
    """会员访问管理员接口必须 403，且写入 permission.denied 审计（越权拦截+审计）。"""
    member = make_user(email="member@imut.edu.cn", role=UserRole.member)

    resp = client.get(ADMIN_USERS, headers=bearer(member))

    assert resp.status_code == 403
    assert resp.json()["code"] == "PERMISSION_DENIED"

    denied = db.scalars(
        select(AuditLog).where(AuditLog.action == "permission.denied")
    ).all()
    assert len(denied) == 1
    assert denied[0].actor_id == member.id
    assert denied[0].result == "denied"
    assert denied[0].target_id == ADMIN_USERS


def test_guest_cannot_review_users(client, db, make_user, bearer) -> None:
    """访客同样无权审核用户。"""
    guest = make_user(email="guest@imut.edu.cn", role=UserRole.guest)
    target_id = _register(client)

    resp = client.post(
        f"{ADMIN_USERS}/{target_id}/approve", headers=bearer(guest), json={}
    )

    assert resp.status_code == 403


def test_disabling_user_invalidates_existing_token(client, db, make_user, bearer) -> None:
    """账号被停用后，已签发的令牌立即失效（状态每次请求从库中读取）。"""
    member = make_user(email="member@imut.edu.cn", role=UserRole.member)
    headers = bearer(member)

    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200

    member.status = UserStatus.disabled.value
    db.commit()

    blocked = client.get("/api/v1/auth/me", headers=headers)
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "ACCOUNT_NOT_APPROVED"


def test_permission_change_takes_effect_immediately(client, db, make_user, bearer) -> None:
    """角色提升为管理员后，无需重新登录即可访问管理员接口。"""
    member = make_user(email="promoted@imut.edu.cn", role=UserRole.member)
    headers = bearer(member)

    assert client.get(ADMIN_USERS, headers=headers).status_code == 403

    member.role = UserRole.admin.value
    db.commit()

    assert client.get(ADMIN_USERS, headers=headers).status_code == 200


def test_audit_logs_are_queryable_and_read_only(client, db, make_user, bearer) -> None:
    """审计日志可查询、可按动作过滤，且不提供删除入口。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    headers = bearer(admin)
    _register(client)

    logs = client.get("/api/v1/admin/audit-logs?action=user.register", headers=headers)
    assert logs.status_code == 200
    body = logs.json()
    assert body["total"] == 1
    assert body["items"][0]["action"] == "user.register"
    assert body["items"][0]["actor_email"] == "candidate@imut.edu.cn"
    assert body["items"][0]["ip_address"]

    deleted = client.delete("/api/v1/admin/audit-logs", headers=headers)
    assert deleted.status_code == 405


def test_audit_log_rejects_pagination_abuse(client, db, make_user, bearer) -> None:
    """分页参数越界必须被参数校验拦截，防止一次性拉取全表。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)

    resp = client.get(
        "/api/v1/admin/audit-logs?page_size=100000", headers=bearer(admin)
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"


def test_approve_unknown_user_returns_404(client, db, make_user, bearer) -> None:
    """审核不存在的用户返回 404。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)

    resp = client.post(
        f"{ADMIN_USERS}/{uuid.uuid4()}/approve", headers=bearer(admin), json={}
    )

    assert resp.status_code == 404
    assert resp.json()["code"] == "USER_NOT_FOUND"
