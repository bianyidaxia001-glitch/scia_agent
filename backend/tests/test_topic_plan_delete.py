"""选题方案的删除接口（M6，2026-12-13）。

## 为什么这个接口值得单独写测试

它是 **M2 走查逼出来的缺口**：走查脚本每次跑都会生成 3–6 条选题方案，
但 `topic_plans` 只有「生成」和「读」，没有「删」。于是走查只能
**直连数据库按 batch_id 删** —— 而那次直连删还出过一次事故
（按时间戳删把 54 条全删了，含 51 条历史数据，靠 git 才恢复）。

**一个连自动化测试都要绕过 API 才能清理的资源，真实用户更没办法。**
补上接口后，走查仍然直连删（因为它要清理的是「本次跑出来的」，语义不同），
但用户至少有了正当途径。

## 三条用例守三件事

1. **能删自己的**，且删干净（条数对得上）
2. **删不了别人的**，且返回 **404 而不是 403** —— 403 会泄露「这个 batch 存在」
3. **带横线的 UUID 也能删** —— 库里存 32 位 hex，API 收的是 36 位带横线，
   不归一化就永远匹配不到（这在 M2 已经踩过一次同样形状的坑）
"""

from __future__ import annotations

import uuid

import pytest

from app.models.research import TopicPlan
from app.models.user import UserRole
from app.schemas.topic_plan import TopicPlanItem
from app.services.topic_planning import save_plans

TOPICS = "/api/v1/topics"


def _seed_plans(db, owner, direction: str = "审计质量与事务所治理") -> uuid.UUID:
    """造一批选题方案，返回 batch_id。"""
    # 必填字段只有 title / reason / tag（其余有默认值）
    plans = [
        TopicPlanItem(
            title=f"选题 {i}：{direction}的实证研究",
            reason=f"基于库内 {i} 篇文献的共同结论",
            tag="审计",
        )
        for i in range(1, 4)
    ]
    batch_id, _rows = save_plans(
        db,
        owner_id=owner.id,
        direction=direction,
        plans=plans,
        doc_titles={},
    )
    return batch_id


def test_delete_own_batch(client, db, make_user, bearer) -> None:
    """删自己的一批：返回删除条数，且库里真的没了。"""
    user = make_user(email="tp-a@imut.edu.cn", username="tp-a")
    batch_id = _seed_plans(db, user)

    before = db.query(TopicPlan).filter(TopicPlan.batch_id == batch_id).count()
    assert before == 3, f"造数据失败：应有 3 条，实际 {before}"

    resp = client.delete(f"{TOPICS}/plans/{batch_id}", headers=bearer(user))
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] == 3

    after = db.query(TopicPlan).filter(TopicPlan.batch_id == batch_id).count()
    assert after == 0, "接口说删了 3 条，但库里还有"


def test_delete_own_batch_with_hyphenated_uuid(client, db, make_user, bearer) -> None:
    """带横线的 UUID 也要能删。

    库里 `batch_id` 是 `Uuid` 列（SQLite 存 32 位无横线 hex），
    而 HTTP 路径上传的通常是标准 36 位带横线形式。
    不归一化的话 `where batch_id == 'xxx-xxx'` 永远匹配不到，
    表现是「明明有这批，却返回 404」—— M2 已经踩过一次同样形状的坑
    （选题清理按 batch_id 删静默不生效）。
    """
    user = make_user(email="tp-b@imut.edu.cn", username="tp-b")
    batch_id = _seed_plans(db, user)

    hyphenated = str(uuid.UUID(str(batch_id).replace("-", "")))
    assert "-" in hyphenated, "构造失败：这应该是带横线的形式"

    resp = client.delete(f"{TOPICS}/plans/{hyphenated}", headers=bearer(user))
    assert resp.status_code == 200, (
        f"{resp.text} —— 带横线的 UUID 删不掉，说明没有做格式归一化"
    )
    assert resp.json()["deleted"] == 3


def test_cannot_delete_others_batch(client, db, make_user, bearer) -> None:
    """删别人的一批：必须 404，**不是 403**。

    403 会说「这个 batch 存在但不属于你」—— 等于告诉对方"有这么一批方案"。
    404 什么都不说。这条与 `library.get_visible` 的口径一致。
    """
    owner = make_user(email="tp-owner@imut.edu.cn", username="tp-owner")
    other = make_user(email="tp-other@imut.edu.cn", username="tp-other")
    batch_id = _seed_plans(db, owner)

    resp = client.delete(f"{TOPICS}/plans/{batch_id}", headers=bearer(other))
    assert resp.status_code == 404, (
        f"越权删除返回了 {resp.status_code}（{resp.text}）。"
        "必须是 404 —— 403 会泄露「这批方案存在」"
    )
    assert db.query(TopicPlan).filter(TopicPlan.batch_id == batch_id).count() == 3, (
        "越权请求把别人的方案删了"
    )


def test_super_admin_can_delete_any_batch(client, db, make_user, bearer) -> None:
    """超管能删任何人的 —— 与 `GET /plans` 的读口径一致（管理员看全部）。"""
    owner = make_user(email="tp-o2@imut.edu.cn", username="tp-o2")
    admin = make_user(email="tp-root@imut.edu.cn", username="tp-root", role=UserRole.admin)
    batch_id = _seed_plans(db, owner)

    resp = client.delete(f"{TOPICS}/plans/{batch_id}", headers=bearer(admin))
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] == 3


def test_delete_unknown_batch_returns_404(client, make_user, bearer) -> None:
    """删不存在的批次：404，不是 500。"""
    user = make_user(email="tp-c@imut.edu.cn", username="tp-c")
    resp = client.delete(f"{TOPICS}/plans/{uuid.uuid4()}", headers=bearer(user))
    assert resp.status_code == 404, resp.text


def test_delete_malformed_batch_returns_422(client, make_user, bearer) -> None:
    """传了不是 UUID 的东西：422，不是 500。"""
    user = make_user(email="tp-d@imut.edu.cn", username="tp-d")
    resp = client.delete(f"{TOPICS}/plans/not-a-uuid", headers=bearer(user))
    assert resp.status_code == 422, resp.text

# ---------------------------------------------------------------- 过程留痕（M6）


def test_generation_meta_records_model_and_doc_titles(db, make_user) -> None:
    """落库时 `generation_meta` 要记下「哪个模型 + 用了哪几篇文献」。

    ## 为什么这条值得存在

    M6「过程留痕」原本以为只差 `jobs.basis`，实际查下来：
    `reviews` 有 `doc_ids / model / prompt_version`，`ideas` 有 `related_docs / model`，
    只有 `topic_plans.generation_meta` 是 `{"generated_at", "source"}` ——
    **只记了时间，没记依据**。

    后果很具体：半年后想复核「这条选题当时依据的是哪几篇文献」，
    只能从 `evidence[].document_id` 反查，而文献可能已被删、标题可能已改。
    存一份标题快照才能复原当时看到的材料。
    """
    user = make_user(email="meta-a@imut.edu.cn", username="meta-a")
    plans = [
        TopicPlanItem(title="选题一", reason="依据 A 篇", tag="审计", doc_ids=["d-1"]),
        TopicPlanItem(title="选题二", reason="依据 B 篇", tag="审计", doc_ids=["d-2"]),
    ]
    save_plans(
        db,
        owner_id=user.id,
        direction="审计质量",
        plans=plans,
        doc_titles={"d-1": "审计收费的决定因素", "d-2": "事务所规模与审计质量"},
        model="deepseek-chat",
    )

    rows = db.query(TopicPlan).all()
    assert len(rows) == 2
    for row in rows:
        meta = row.generation_meta or {}
        assert meta.get("model") == "deepseek-chat", (
            f"没记模型名，实际 meta={meta} —— "
            "「同一个方向为什么两次结果不同」就答不出第一条"
        )
        assert meta.get("doc_titles") == {
            "d-1": "审计收费的决定因素",
            "d-2": "事务所规模与审计质量",
        }, f"没记文献标题快照，实际 meta={meta}"

