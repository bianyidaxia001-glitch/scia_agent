"""简报接口的验收用例（FR1.4 生成与内容 / FR1.5 审核与发送）。"""

import uuid

from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.brief import Brief, BriefDelivery, BriefItem
from app.models.search import KeywordGroup, SearchRun
from app.models.user import UserRole

BRIEFS = "/api/v1/briefs"


def _actions(db) -> list[str]:
    db.expire_all()
    return [row.action for row in db.scalars(select(AuditLog).order_by(AuditLog.created_at)).all()]


def _generate(client, headers, **overrides) -> dict:
    payload = {"period": "manual", "lookback_hours": 24, "min_score": 0.5, **overrides}
    response = client.post(f"{BRIEFS}/generate", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------------------
# 生成（FR1.4）
# --------------------------------------------------------------------------------------


def test_generate_brief_returns_full_item_fields(client, db, make_user, bearer, seed_search_hits) -> None:
    """生成简报：条目包含标题、作者、来源、摘要、相关性评分、推荐理由、链接。"""
    user = make_user(email="member@imut.edu.cn", full_name="张同学")
    seed_search_hits(owner=user, count=2, top_score=0.9)

    body = _generate(client, bearer(user))

    assert body["status"] == "draft"
    assert body["items_count"] == 2
    assert body["owner_display_name"] == "张同学"
    assert body["generation_ms"] is not None
    assert len(body["items"]) == 2

    first = body["items"][0]
    assert first["rank"] == 1
    assert first["title"]
    assert first["authors"] == ["San Zhang"]
    assert first["source"] == "crossref"
    assert first["venue"] == "Additive Manufacturing"
    assert first["year"] == 2024
    assert first["abstract_snippet"]
    assert first["relevance_score"] == 0.9
    assert "命中" in first["recommend_reason"]
    assert first["url"] and first["doi"]
    assert "brief.generate" in _actions(db)


def test_generate_brief_without_candidates_returns_422(client, make_user, bearer) -> None:
    """没有达标命中时给出可操作错误。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(f"{BRIEFS}/generate", headers=bearer(user), json={"min_score": 0.5})

    assert resp.status_code == 422
    assert resp.json()["code"] == "NO_BRIEF_CANDIDATES"


def test_generate_brief_with_foreign_group_returns_404(client, db, make_user, bearer, seed_search_hits) -> None:
    """不能用他人的私有关键词组生成简报。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    group = seed_search_hits(owner=owner, count=1)[0]

    resp = client.post(
        f"{BRIEFS}/generate", headers=bearer(other), json={"group_id": str(group.id)}
    )

    assert resp.status_code == 404


# --------------------------------------------------------------------------------------
# 审核流程（FR1.5）
# --------------------------------------------------------------------------------------


def test_review_flow_submit_then_approve(client, db, make_user, bearer, seed_search_hits) -> None:
    """完整审核链路：草稿 → 提交 → 管理员通过 → 进入发送队列。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    headers = bearer(admin)
    brief = _generate(client, headers)

    submitted = client.post(f"{BRIEFS}/{brief['id']}/submit", headers=headers)
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "pending_review"

    # 审核队列里能查到
    queue = client.get(f"{BRIEFS}?status=pending_review", headers=headers).json()
    assert queue["total"] == 1

    approved = client.post(
        f"{BRIEFS}/{brief['id']}/approve", headers=headers, json={"reason": "内容合规"}
    )
    assert approved.status_code == 200
    body = approved.json()
    assert body["status"] == "approved"
    assert body["reviewed_by"] == str(admin.id)
    assert body["scheduled_send_at"] is not None
    assert "brief.approve" in _actions(db)


def test_member_cannot_approve_or_reject(client, make_user, bearer, seed_search_hits) -> None:
    """非管理员不能审核（否则等于绕过审核）。"""
    member = make_user(email="member@imut.edu.cn")
    seed_search_hits(owner=member, count=1)
    headers = bearer(member)
    brief = _generate(client, headers)
    client.post(f"{BRIEFS}/{brief['id']}/submit", headers=headers)

    approve = client.post(f"{BRIEFS}/{brief['id']}/approve", headers=headers, json={})
    reject = client.post(f"{BRIEFS}/{brief['id']}/reject", headers=headers, json={"reason": "不行"})

    assert approve.status_code == 403
    assert reject.status_code == 403


def test_reject_requires_reason(client, make_user, bearer, seed_search_hits) -> None:
    """驳回必须填写原因。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    headers = bearer(admin)
    brief = _generate(client, headers)
    client.post(f"{BRIEFS}/{brief['id']}/submit", headers=headers)

    no_reason = client.post(f"{BRIEFS}/{brief['id']}/reject", headers=headers, json={})
    assert no_reason.status_code == 422

    rejected = client.post(
        f"{BRIEFS}/{brief['id']}/reject", headers=headers, json={"reason": "来源不可靠"}
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["review_reason"] == "来源不可靠"


def test_update_brief_removes_items(client, db, make_user, bearer, seed_search_hits) -> None:
    """修改简报：移除条目并重新编号。"""
    user = make_user(email="member@imut.edu.cn")
    seed_search_hits(owner=user, count=3)
    headers = bearer(user)
    brief = _generate(client, headers)

    removed = brief["items"][0]["id"]
    resp = client.patch(
        f"{BRIEFS}/{brief['id']}",
        headers=headers,
        json={"title": "人工修订后的标题", "remove_item_ids": [removed]},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "人工修订后的标题"
    assert body["items_count"] == 2
    assert [item["rank"] for item in body["items"]] == [1, 2]
    assert "brief.update" in _actions(db)


def test_update_after_approval_is_rejected(client, make_user, bearer, seed_search_hits) -> None:
    """审核通过后不可再改内容。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    headers = bearer(admin)
    brief = _generate(client, headers)
    client.post(f"{BRIEFS}/{brief['id']}/submit", headers=headers)
    client.post(f"{BRIEFS}/{brief['id']}/approve", headers=headers, json={})

    resp = client.patch(f"{BRIEFS}/{brief['id']}", headers=headers, json={"title": "偷偷改"})

    assert resp.status_code == 409


# --------------------------------------------------------------------------------------
# 发送（FR1.4 通道与成功率）
# --------------------------------------------------------------------------------------


def test_send_before_approval_returns_409(client, make_user, bearer, seed_search_hits) -> None:
    """未通过审核不能发送。"""
    user = make_user(email="member@imut.edu.cn")
    seed_search_hits(owner=user, count=1)
    headers = bearer(user)
    brief = _generate(client, headers)
    client.post(f"{BRIEFS}/{brief['id']}/submit", headers=headers)

    resp = client.post(f"{BRIEFS}/{brief['id']}/send", headers=headers)

    assert resp.status_code == 409
    assert resp.json()["code"] == "BRIEF_NOT_APPROVED"


def test_send_records_deliveries(client, db, make_user, bearer, seed_search_hits) -> None:
    """发送后写入投递记录：站内成功、邮件在未配置 SMTP 时跳过并说明原因。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    headers = bearer(admin)
    brief = _generate(client, headers)
    client.post(f"{BRIEFS}/{brief['id']}/submit", headers=headers)
    client.post(f"{BRIEFS}/{brief['id']}/approve", headers=headers, json={})

    resp = client.post(f"{BRIEFS}/{brief['id']}/send", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["brief"]["status"] == "sent"
    assert body["brief"]["sent_at"] is not None
    channels = {item["channel"]: item["status"] for item in body["deliveries"]}
    assert channels == {"inbox": "success", "email": "skipped"}
    assert "跳过 1 条" in body["message"]

    deliveries = client.get(f"{BRIEFS}/{brief['id']}/deliveries", headers=headers).json()
    assert len(deliveries) == 2
    assert "brief.send" in _actions(db)
    assert db.scalars(select(BriefDelivery)).all() is not None


def test_delivery_stats_admin_only_and_excludes_skipped(
    client, make_user, bearer, seed_search_hits
) -> None:
    """投递统计：仅管理员可见，且 skipped 不计入成功率分母。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    member = make_user(email="member@imut.edu.cn", username="member")
    seed_search_hits(owner=admin, count=1)
    headers = bearer(admin)
    brief = _generate(client, headers)
    client.post(f"{BRIEFS}/{brief['id']}/submit", headers=headers)
    client.post(f"{BRIEFS}/{brief['id']}/approve", headers=headers, json={})
    client.post(f"{BRIEFS}/{brief['id']}/send", headers=headers)

    stats = client.get(f"{BRIEFS}/delivery-stats", headers=headers)
    assert stats.status_code == 200
    body = stats.json()
    assert body["success"] == 1
    assert body["skipped"] == 1
    assert body["attempted"] == 1
    assert body["success_rate"] == 1.0
    assert body["by_channel"]["email"]["skipped"] == 1

    assert client.get(f"{BRIEFS}/delivery-stats", headers=bearer(member)).status_code == 403


# --------------------------------------------------------------------------------------
# 定时任务手动触发（运维与验收）
# --------------------------------------------------------------------------------------


def test_manual_scheduler_triggers_are_admin_only(client, make_user, bearer) -> None:
    """定时任务手动触发接口仅管理员可用。"""
    member = make_user(email="member@imut.edu.cn")

    assert client.post(f"{BRIEFS}/scheduler/run-searches", headers=bearer(member)).status_code == 403
    assert client.post(f"{BRIEFS}/scheduler/dispatch", headers=bearer(member)).status_code == 403


def test_manual_scheduler_dispatch_sends_due_brief(
    client, db, make_user, bearer, seed_search_hits
) -> None:
    """手动触发发送扫描：已审核且到期的简报会被发出（不需要等 Beat）。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    headers = bearer(admin)
    brief = _generate(client, headers)
    client.post(f"{BRIEFS}/{brief['id']}/submit", headers=headers)
    client.post(f"{BRIEFS}/{brief['id']}/approve", headers=headers, json={})

    resp = client.post(f"{BRIEFS}/scheduler/dispatch", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["task"] == "dispatch_due_briefs"
    assert body["summary"]["sent_briefs"] == 1
    assert client.get(f"{BRIEFS}/{brief['id']}", headers=headers).json()["status"] == "sent"
    assert "search.scheduled_run" in _actions(db)


# --------------------------------------------------------------------------------------
# 可见性与删除
# --------------------------------------------------------------------------------------


def test_briefs_are_only_visible_to_owner_or_admin(client, db, make_user, bearer, seed_search_hits) -> None:
    """简报可见范围：本人 + 管理员。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=owner, count=1)
    brief = _generate(client, bearer(owner))

    assert client.get(f"{BRIEFS}/{brief['id']}", headers=bearer(other)).status_code == 404
    assert client.get(f"{BRIEFS}?mine=true", headers=bearer(other)).json()["total"] == 0
    assert client.get(f"{BRIEFS}/{brief['id']}", headers=bearer(admin)).status_code == 200
    # 管理员可按状态查看审核队列
    assert client.get(f"{BRIEFS}?status=draft", headers=bearer(admin)).json()["total"] == 1


def test_delete_draft_brief_and_guard_sent(client, db, make_user, bearer, seed_search_hits) -> None:
    """草稿可删除（含条目与投递记录）；已发送的不可删除。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=2)
    headers = bearer(admin)

    draft = _generate(client, headers)
    assert client.delete(f"{BRIEFS}/{draft['id']}", headers=headers).status_code == 204
    db.expire_all()
    assert db.get(Brief, uuid.UUID(draft["id"])) is None
    assert db.scalars(select(BriefItem).where(BriefItem.brief_id == uuid.UUID(draft["id"]))).all() == []

    sent_brief = _generate(client, headers)
    client.post(f"{BRIEFS}/{sent_brief['id']}/submit", headers=headers)
    client.post(f"{BRIEFS}/{sent_brief['id']}/approve", headers=headers, json={})
    client.post(f"{BRIEFS}/{sent_brief['id']}/send", headers=headers)

    resp = client.delete(f"{BRIEFS}/{sent_brief['id']}", headers=headers)
    assert resp.status_code == 409
    db.expire_all()
    assert len(db.scalars(select(BriefDelivery)).all()) == 2


def test_briefs_require_authentication(client) -> None:
    """未登录不得访问简报接口。"""
    assert client.get(BRIEFS).status_code == 401
    assert client.post(f"{BRIEFS}/generate", json={}).status_code == 401


def test_deleting_keyword_group_keeps_brief_and_clears_reference(
    client, db, make_user, bearer, seed_search_hits
) -> None:
    """删除关键词组后：检索历史被清理，已生成简报保留但解除引用（避免外键冲突）。"""
    user = make_user(email="member@imut.edu.cn")
    group = seed_search_hits(owner=user, count=1)[0]
    group_id = group.id
    headers = bearer(user)
    brief = _generate(client, headers, group_id=str(group_id))

    endpoint = f"/api/v1/search/keyword-groups/{group_id}"
    assert client.delete(endpoint, headers=headers).status_code == 204

    db.expire_all()
    assert db.get(KeywordGroup, group_id) is None
    assert db.scalars(select(SearchRun)).all() == []
    kept = db.get(Brief, uuid.UUID(brief["id"]))
    assert kept is not None
    assert kept.group_id is None
    assert kept.items_count == 1
