"""我的操作历史（C2）的测试。

## 重心：actor 隔离与噪音过滤

这个接口直接读 `audit_logs`，而那张表里有**所有人**的操作记录。所以：

1. **必须只返回自己的** —— 漏写 `actor_id` 过滤时不会有任何报错，
   只是列表里多了别人的操作，而"多出来的记录"看起来和正常的没区别。
   admin 也一样（这个接口没有 admin 分支）。
2. **必须滤掉登录噪音** —— 实测演示库 54% 是 `auth.login.success`。
   不滤的话第一屏全是登录记录，面板等于废掉。
   但 `include_noise=true` 要能把它们拿回来（排查异地登录时会用到）。
3. **失败/被拒的记录必须进历史** —— "以为删掉了其实被拒"是最需要回看的情况。

## 为什么不断言 detail 的具体内容

`detail` 是各业务模块自己塞的字典，结构不统一（文献是 `title`、导出是 `bytes`）。
接口只保证"原样透传"，测试断言它存在即可。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest

from app.models.user import UserRole
from app.services.activity import (
    MAX_PAGE_SIZE,
    NOISE_ACTIONS,
    NOISE_PREFIXES,
    counts_by_result,
    is_noise,
    list_activity,
)

ACTIVITY = "/api/v1/me/activity"


def _log(
    db,
    user,
    *,
    action: str = "document.create",
    result: str = "success",
    target_type: str | None = "document",
    target_id: str | None = None,
    reason: str | None = None,
    detail: dict | None = None,
    minutes_ago: int = 0,
):
    from app.models.audit import AuditLog

    row = AuditLog(
        actor_id=user.id,
        actor_email=user.email,
        action=action,
        result=result,
        target_type=target_type,
        target_id=target_id or str(uuid.uuid4()),
        reason=reason,
        detail=detail,
        created_at=datetime(2026, 11, 27, 12, 0) - timedelta(minutes=minutes_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# ---------------- 纯函数：噪音判定 ----------------


class TestIsNoise:
    @pytest.mark.parametrize(
        "action",
        ["auth.login.success", "auth.login.failed", "auth.login.blocked"],
    )
    def test_登录三种结果都算噪音(self, action):
        assert is_noise(action) is True

    def test_检索算噪音_一次问答多轮_且是读操作(self):
        assert is_noise("rag.search") is True

    def test_写操作不算噪音(self):
        for action in ("document.create", "document.delete", "paper.export", "qa.ask"):
            assert is_noise(action) is False

    def test_前缀匹配能覆盖将来新增的auth动作(self):
        # 后端加了 auth.refresh 之类，不用改这里
        assert is_noise("auth.logout") is True

    def test_前缀带点_所以不会误伤相似命名的动作(self):
        """`auth.` 的**点**很重要。

        写测试时我以为 `authorization.revoke` 会被 `auth.` 吃掉 —— 实际不会：
        比较的是前 5 个字符 `auth.`，而 `authorization` 的第 5 个字符是 `o`。
        这条用例记录的是"点让前缀变精确"这个性质，防止有人图省事写成 `auth`
        （那才会误伤 `authorization.*`）。
        """
        assert is_noise("authorization.revoke") is False
        assert is_noise("document.audit_export") is False
        # 去掉点就会误伤 —— 用一条反例把"为什么必须带点"钉住
        assert "authorization.revoke".startswith("auth") is True
        assert "authorization.revoke".startswith("auth.") is False


# ---------------- 接口：actor 隔离 ----------------


def test_requires_login(client):
    assert client.get(ACTIVITY).status_code in (401, 403)


def test_only_returns_own_records(client, make_user, bearer, db):
    """别人的操作绝不出现在我的历史里。"""
    me = make_user(email="ac1a@imut.edu.cn")
    other = make_user(email="ac1b@imut.edu.cn")
    _log(db, me, detail={"title": "我的操作"})
    _log(db, other, detail={"title": "别人的操作"})

    payload = client.get(ACTIVITY, headers=bearer(me)).json()

    details = [item.get("detail") or {} for item in payload["items"]]
    titles = [d.get("title") for d in details]
    assert "我的操作" in titles
    assert "别人的操作" not in titles
    assert payload["total"] == 1


def test_admin_sees_only_own_too(client, make_user, bearer, db):
    """admin 在这个接口里也只看到自己的 —— 想看全部走 /admin/audit-logs。"""
    admin = make_user(email="ac2admin@imut.edu.cn", role=UserRole.admin)
    owner = make_user(email="ac2owner@imut.edu.cn")
    _log(db, admin, detail={"title": "管理员自己的"})
    _log(db, owner, detail={"title": "成员的操作"})

    payload = client.get(ACTIVITY, headers=bearer(admin)).json()

    titles = [(item.get("detail") or {}).get("title") for item in payload["items"]]
    assert "管理员自己的" in titles
    assert "成员的操作" not in titles


def test_actor_email_fallback(client, make_user, bearer, db):
    """历史数据里 `actor_id` 可能为空，但有邮箱 —— 也要算进来。

    只按 id 过滤会让早期记录凭空消失，而用户会以为"系统没记"。
    """
    from app.models.audit import AuditLog

    me = make_user(email="ac3@imut.edu.cn")
    db.add(
        AuditLog(
            actor_id=None,
            actor_email=me.email,
            action="document.create",
            result="success",
            detail={"title": "早期无 id 的记录"},
            created_at=datetime(2026, 1, 1),
        )
    )
    db.commit()

    payload = client.get(ACTIVITY, headers=bearer(me)).json()

    titles = [(item.get("detail") or {}).get("title") for item in payload["items"]]
    assert "早期无 id 的记录" in titles


# ---------------- 接口：噪音过滤 ----------------


def test_login_noise_excluded_by_default(client, make_user, bearer, db):
    me = make_user(email="ac4@imut.edu.cn")
    for index in range(5):
        _log(db, me, action="auth.login.success", minutes_ago=index)
    _log(db, me, action="document.delete", detail={"title": "真正的操作"})

    payload = client.get(ACTIVITY, headers=bearer(me)).json()

    actions = [item["action"] for item in payload["items"]]
    assert "auth.login.success" not in actions
    assert "document.delete" in actions
    assert payload["total"] == 1, "登录记录不该计入 total"


def test_include_noise_brings_them_back(client, make_user, bearer, db):
    me = make_user(email="ac5@imut.edu.cn")
    _log(db, me, action="auth.login.success")
    _log(db, me, action="document.create")

    payload = client.get(f"{ACTIVITY}?include_noise=true", headers=bearer(me)).json()

    actions = [item["action"] for item in payload["items"]]
    assert "auth.login.success" in actions
    assert "document.create" in actions
    assert payload["total"] == 2


def test_rag_search_excluded(client, make_user, bearer, db):
    me = make_user(email="ac6@imut.edu.cn")
    _log(db, me, action="rag.search")
    _log(db, me, action="qa.ask")

    actions = [i["action"] for i in client.get(ACTIVITY, headers=bearer(me)).json()["items"]]

    assert "rag.search" not in actions, "检索是读操作，一次问答多轮，噪音太大"
    assert "qa.ask" in actions, "提问是用户关心的动作"


# ---------------- 接口：结果与原因 ----------------


def test_failure_and_denied_are_included_with_reason(client, make_user, bearer, db):
    """失败与被拒必须进历史，而且要带原因。

    "以为删掉了、其实被拒"是最需要回看的情况 —— 只显示成功的记录，
    用户就无法解释"为什么那篇文献还在"。
    """
    me = make_user(email="ac7@imut.edu.cn")
    _log(db, me, action="document.delete", result="denied", reason="只能修改自己上传的文献")
    _log(db, me, action="document.merge", result="failure", reason="没有可合并的来源文献")

    payload = client.get(ACTIVITY, headers=bearer(me)).json()

    by_action = {item["action"]: item for item in payload["items"]}
    assert by_action["document.delete"]["result"] == "denied"
    assert "只能修改自己" in by_action["document.delete"]["reason"]
    assert by_action["document.merge"]["result"] == "failure"
    assert payload["not_success"] == 2


def test_not_success_matches_list_scope(client, make_user, bearer, db):
    """`not_success` 的口径必须与列表一致，否则会出现"顶部说 3 条、列表里 1 条"。"""
    me = make_user(email="ac8@imut.edu.cn")
    _log(db, me, action="document.delete", result="denied")
    _log(db, me, action="auth.login.success", result="success")  # 噪音，两边都不算

    payload = client.get(ACTIVITY, headers=bearer(me)).json()

    assert payload["total"] == 1
    assert payload["not_success"] == 1


# ---------------- 接口：分页与顺序 ----------------


def test_newest_first(client, make_user, bearer, db):
    me = make_user(email="ac9@imut.edu.cn")
    _log(db, me, detail={"title": "早的"}, minutes_ago=10)
    _log(db, me, detail={"title": "晚的"}, minutes_ago=0)

    titles = [
        (item.get("detail") or {}).get("title")
        for item in client.get(ACTIVITY, headers=bearer(me)).json()["items"]
    ]

    assert titles == ["晚的", "早的"]


def test_pagination(client, make_user, bearer, db):
    me = make_user(email="ac10@imut.edu.cn")
    for index in range(5):
        _log(db, me, minutes_ago=index)

    first = client.get(f"{ACTIVITY}?page=1&page_size=2", headers=bearer(me)).json()
    second = client.get(f"{ACTIVITY}?page=2&page_size=2", headers=bearer(me)).json()

    assert len(first["items"]) == 2
    assert len(second["items"]) == 2
    assert first["total"] == 5
    ids_first = {item["id"] for item in first["items"]}
    ids_second = {item["id"] for item in second["items"]}
    assert ids_first.isdisjoint(ids_second), "两页不能有重复项"


def test_page_size_capped(client, make_user, bearer, db):
    me = make_user(email="ac11@imut.edu.cn")
    resp = client.get(f"{ACTIVITY}?page_size={MAX_PAGE_SIZE + 1}", headers=bearer(me))
    assert resp.status_code == 422, "超过上限要明确拒绝，不能静默截断"


def test_empty_history(client, make_user, bearer, db):
    me = make_user(email="ac12@imut.edu.cn")
    payload = client.get(ACTIVITY, headers=bearer(me)).json()
    assert payload["items"] == []
    assert payload["total"] == 0
    assert payload["not_success"] == 0


# ---------------- 服务层直调（口径一致性） ----------------


def test_service_and_api_agree(client, make_user, bearer, db):
    """服务层与接口层给出的 total 必须一致（历史上出现过两处口径漂移）。"""
    me = make_user(email="ac13@imut.edu.cn")
    _log(db, me, action="document.create")
    _log(db, me, action="auth.login.success")
    _log(db, me, action="document.delete", result="denied")

    api_total = client.get(ACTIVITY, headers=bearer(me)).json()["total"]
    service_page = list_activity(db, viewer=me)
    service_counts = counts_by_result(db, viewer=me)

    assert api_total == service_page.total == service_counts["total"] == 2
    assert service_counts["not_success"] == 1


def test_noise_constants_documented_shape():
    """噪音规则以常量暴露，便于将来加白名单/黑名单时改一处。"""
    assert "auth." in NOISE_PREFIXES
    assert "rag.search" in NOISE_ACTIONS
