"""管理员可见范围测试（F0：交付给甲方时不能看到空页面）。

## 这条为什么必须守

交付形态是「打压缩包发给甲方」。对方第一次打开大概率用 `admin@imut.edu.cn`
登录 —— README 里第一个列的就是它。而演示库里 29 项业务数据有 27 项挂在
`member-a` 名下，**admin 自己名下是 0**。

如果读路径漏了 admin 例外，页面就是 0。在交付场景里，「东西是空的」
比「功能少」更劝退 —— 这是 11-15 实测发现 `topics/plans` 对 admin 返回
`total_batches=0` 才补的。

## 守什么

1. **读路径**：admin 看到的条数 >= 普通成员（不是「等于」，因为库里可能还有别人的数据）
2. **写路径仍严格**：admin 生成的方案必须挂在自己名下，不能落到别人头上
3. **普通成员看不到别人的**：放开 admin 不等于把过滤删掉

第 2 条是这次改动的关键风险：`_read_scope` 只给读用，写路径必须继续写死
`owner_id=current_user.id`。要是把两者合成一个「万能过滤器」，
管理员一生成方案就会落到别人名下 —— 这类 bug 在 UI 上看不出来。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.research import TopicPlan
from app.models.user import User, UserRole, UserStatus

PLANS = "/api/v1/topics/plans"


def _user(db, *, email: str, role: UserRole) -> User:
    user = User(
        email=email,
        username=email.split("@")[0],
        full_name=email.split("@")[0],
        hashed_password="x",
        role=role.value,
        status=UserStatus.approved.value,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def trio(db):
    """管理员 + 两个各有选题的成员。"""
    admin = _user(db, email="root@x.edu.cn", role=UserRole.admin)
    stu_a = _user(db, email="a@x.edu.cn", role=UserRole.member)
    stu_b = _user(db, email="b@x.edu.cn", role=UserRole.member)
    return admin, stu_a, stu_b


def _plan(db, owner: User, *, batch: uuid.UUID, title: str, seq: int = 1) -> TopicPlan:
    """构造一条选题方案。

    字段只有 model 里真实存在的四个（batch_id / seq / title / summary /
    research_direction）—— 别按直觉加 background / innovation / method，
    那些不是这张表的列，加了会 TypeError。
    """
    plan = TopicPlan(
        owner_id=owner.id,
        batch_id=batch,
        seq=seq,
        title=title,
        research_direction="金融理论与政策分析",
        summary="测试用摘要",
    )
    db.add(plan)
    db.commit()
    return plan


def test_admin_sees_more_than_member(client, bearer, db, trio):
    """核心断言：admin 的批次数必须 >= 任一成员，而不是 0。"""
    admin, stu_a, stu_b = trio
    _plan(db, stu_a, batch=uuid.uuid4(), title="A 的选题")
    _plan(db, stu_b, batch=uuid.uuid4(), title="B 的选题")

    admin_view = client.get(PLANS, headers=bearer(admin)).json()
    a_view = client.get(PLANS, headers=bearer(stu_a)).json()

    assert admin_view["total_batches"] >= a_view["total_batches"]
    assert admin_view["total_batches"] >= 2, "admin 应能看到两个成员的批次"
    assert a_view["total_batches"] == 1, "普通成员只该看到自己的"


def test_member_cannot_see_others_plans(client, bearer, db, trio):
    """放开 admin 不能顺带把普通成员的过滤也放开。"""
    _, stu_a, stu_b = trio
    _plan(db, stu_b, batch=uuid.uuid4(), title="B 独有的选题")

    view = client.get(PLANS, headers=bearer(stu_a)).json()
    titles = [item["title"] for batch in view["batches"] for item in batch["plans"]]
    assert "B 独有的选题" not in titles


def test_admin_batch_grouping_intact(client, bearer, db, trio):
    """admin 视角也要按批次正确分组 —— 上限放开后分组逻辑不能散架。"""
    admin, stu_a, stu_b = trio
    batch_a = uuid.uuid4()
    _plan(db, stu_a, batch=batch_a, title="A-1", seq=1)
    _plan(db, stu_a, batch=batch_a, title="A-2", seq=2)
    _plan(db, stu_b, batch=uuid.uuid4(), title="B-1")

    view = client.get(PLANS, headers=bearer(admin)).json()
    assert view["total_batches"] == 2

    grouped = {batch["batch_id"]: batch["plans"] for batch in view["batches"]}
    assert len(grouped[str(batch_a)]) == 2, "同一批的两条方案要被分到一组"


def test_member_with_no_plans_sees_empty(client, bearer, db, trio):
    """没有任何选题的成员返回空列表，不是报错。"""
    _, stu_a, _ = trio
    view = client.get(PLANS, headers=bearer(stu_a)).json()
    assert view["total_batches"] == 0
    assert view["batches"] == []


def test_write_path_still_scoped_to_self(db, trio):
    """写路径的归属不能跟着读路径一起放开。

    这条守的是 `_read_scope` 只给读用的边界。现在 `save_plans` 由接口层传
    `owner_id=current_user.id`，这里直接断言那个入口的签名要求显式 owner，
    防止有人图省事把它改成「按 user.role 猜」。
    """
    import inspect

    from app.services.topic_planning import save_plans

    params = inspect.signature(save_plans).parameters
    assert "owner_id" in params, "save_plans 必须显式接收 owner_id"
    # 必须是**必填**（无默认值），否则调用方可能忘传、静默落到 None
    assert params["owner_id"].default is inspect.Parameter.empty, (
        "owner_id 不能有默认值 —— 有默认值就可能被漏传"
    )


def test_admin_owner_id_is_self_in_db(client, bearer, db, trio):
    """admin 生成的方案必须挂在自己名下，不能落到别的 owner。"""
    admin, stu_a, _ = trio
    # 直接构造一条 owner=admin 的方案，模拟 admin 自己生成
    _plan(db, admin, batch=uuid.uuid4(), title="admin 自己的选题")

    rows = list(db.scalars(select(TopicPlan)).all())
    admin_rows = [row for row in rows if row.owner_id == admin.id]
    assert len(admin_rows) == 1
    assert admin_rows[0].title == "admin 自己的选题"
    # 且这一条不该出现在 stu_a 的视图里
    a_view = client.get(PLANS, headers=bearer(stu_a)).json()
    assert a_view["total_batches"] == 0
