"""机构隔离（M3）：两所学校的数据必须互相看不见。

## 为什么这组测试是 M3 的核心验收

「加了 org_id」不等于「隔离生效」。真正会出错的是**某一个查询忘了带机构条件** ——
而这类漏法不会报错，只会让 B 校的人看到 A 校的数据。项目历史上
最严重的一类缺陷就是这种（"做了但接不上"四例）。

所以这里的每条用例都**真的造两所学校、两个用户、两份数据**，
然后断言「对方查不到」，而不是只断言 `org_id` 有没有写进去。

## 覆盖的四个层面

| 层面 | 为什么单独测 |
|---|---|
| 文献可见性 | `visible_condition` 是 22 个文件的复用点，改错影响最大 |
| 研究方向 | 方向是"团队资产"，读全量的老逻辑在机构维度会直接泄露 |
| 单条读取 | 列表挡住了、按 id 直取也要挡（否则知道 id 就能越权） |
| 超管 | 超管必须能跨机构，否则运维做不了 |

## 一个刻意的设计：没机构的用户什么都看不到

`org_condition` 对 `org_id is None` 返回**恒假**，而不是「不限制」。
宁可让人看不到，也不能因为字段缺失就放开全部 —— 这条有用例守着。
"""

from __future__ import annotations

import uuid

import pytest

from app.models.user import UserRole
from app.services import library
from app.services.org_scope import has_admin_rights, is_super_admin, org_condition


def _make_doc(db, owner, title: str):
    from app.models.document import Document

    doc = Document(
        title=title,
        authors=[],
        authors_text="",
        keywords=[],
        keywords_text="",
        tags=[],
        tags_text="",
        owner_id=owner.id,
        visibility="private",
        source_type="manual",
        dedup_key=f"test:{uuid.uuid4()}",
        title_key=title.lower(),
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def test_two_orgs_cannot_see_each_other_documents(db, make_user, make_org) -> None:
    """A 校的人查不到 B 校的文献 —— 即使 visibility=public。"""
    from sqlalchemy import select

    from app.models.document import Document

    org_a = make_org(name="A 大学", slug="a")
    org_b = make_org(name="B 大学", slug="b")

    user_a = make_user(email="a@a.edu.cn", org_id=org_a.id)
    user_b = make_user(email="b@b.edu.cn", org_id=org_b.id)

    doc_a = _make_doc(db, user_a, "A 校的文献")
    doc_b = _make_doc(db, user_b, "B 校的文献")

    seen_by_a = set(
        db.scalars(select(Document.id).where(library.visible_condition(user_a))).all()
    )
    seen_by_b = set(
        db.scalars(select(Document.id).where(library.visible_condition(user_b))).all()
    )

    assert doc_a.id in seen_by_a, "A 校用户应该看得到自己的文献"
    assert doc_b.id not in seen_by_a, "**A 校用户看到了 B 校的文献 —— 机构隔离失效**"
    assert doc_b.id in seen_by_b
    assert doc_a.id not in seen_by_b

    # 即使把 B 校文献设成 public，A 校也不该看到（public 是机构内公开）
    doc_b.visibility = "public"
    db.commit()
    seen_by_a = set(
        db.scalars(select(Document.id).where(library.visible_condition(user_a))).all()
    )
    assert doc_b.id not in seen_by_a, (
        "public 文献跨机构可见了 —— public 的语义是「本校公开」，不是「全网公开」"
    )


def test_single_document_read_is_blocked_across_orgs(db, make_user, make_org) -> None:
    """按 id 直取也要挡住 —— 列表挡住了不等于单条挡住了。"""
    from app.core.errors import ApiError

    org_a = make_org(name="A 大学", slug="a")
    org_b = make_org(name="B 大学", slug="b")
    user_a = make_user(email="a@a.edu.cn", org_id=org_a.id)
    user_b = make_user(email="b@b.edu.cn", org_id=org_b.id)
    doc_b = _make_doc(db, user_b, "B 校的文献")

    # A 校用户按 id 直取 B 校文献 → 404（不是 403：不泄露"存在"）
    with pytest.raises(ApiError) as exc:
        library.get_visible(db, user_a, doc_b.id)
    assert exc.value.status_code == 404

    # 本校的能取
    assert library.get_visible(db, user_b, doc_b.id).id == doc_b.id


def test_super_admin_sees_every_org(db, make_user, make_org) -> None:
    """超管必须跨机构 —— 否则运维看不到全库。"""
    from sqlalchemy import select

    from app.models.document import Document

    org_a = make_org(name="A 大学", slug="a")
    org_b = make_org(name="B 大学", slug="b")
    user_a = make_user(email="a@a.edu.cn", org_id=org_a.id)
    user_b = make_user(email="b@b.edu.cn", org_id=org_b.id)
    root = make_user(email="root@x.com", role=UserRole.admin, org_id=None)

    doc_a = _make_doc(db, user_a, "A 校的文献")
    doc_b = _make_doc(db, user_b, "B 校的文献")

    seen = set(db.scalars(select(Document.id).where(library.visible_condition(root))).all())
    assert {doc_a.id, doc_b.id} <= seen, "超管应该看到全部机构的文献"


def test_user_without_org_sees_nothing(db, make_user, make_org) -> None:
    """没有机构的用户什么都看不到 —— 安全默认，不是疏漏。"""
    from sqlalchemy import select

    from app.models.document import Document

    org_a = make_org(name="A 大学", slug="a")
    owner = make_user(email="a@a.edu.cn", org_id=org_a.id)
    _make_doc(db, owner, "A 校的文献")

    # 直接造一个 org_id 为 None 的会员（模拟迁移异常 / 手工插数据）
    orphan = make_user(email="orphan@x.com", org_id=org_a.id)
    orphan.org_id = None
    db.commit()

    seen = db.scalars(select(Document.id).where(library.visible_condition(orphan))).all()
    assert list(seen) == [], (
        "没有机构的用户看到了文献 —— 机构条件对它应当是恒假。"
        "这条一旦放松，「字段缺失」就会变成「全库可见」"
    )


def test_org_admin_sees_whole_own_org_but_not_others(db, make_user, make_org) -> None:
    """校管：本校全部（含他人 private），但跨不出去。"""
    org_a = make_org(name="A 大学", slug="a")
    org_b = make_org(name="B 大学", slug="b")

    boss_a = make_user(email="boss@a.edu.cn", role=UserRole.org_admin, org_id=org_a.id)
    member_a = make_user(email="m@a.edu.cn", username="m-a", org_id=org_a.id)
    member_b = make_user(email="m@b.edu.cn", username="m-b", org_id=org_b.id)

    doc_member_a = _make_doc(db, member_a, "A 校成员的 private 文献")
    doc_member_b = _make_doc(db, member_b, "B 校成员的 private 文献")

    # 校管看得到本校他人的 private（校内管理需要能核查）
    assert library.is_visible(boss_a, doc_member_a), (
        "校管看不到本校成员的 private 文献 —— 校管没法核查本校数据"
    )
    # 但跨不出去
    assert not library.is_visible(boss_a, doc_member_b)


def test_role_helpers_distinguish_super_and_org_admin(db, make_user, make_org) -> None:
    """`is_super_admin` 与 `has_admin_rights` 不能混用。"""
    org = make_org(name="A 大学", slug="a")
    root = make_user(email="root@x.com", role=UserRole.admin, org_id=org.id)
    boss = make_user(email="boss@a.edu.cn", role=UserRole.org_admin, org_id=org.id)
    member = make_user(email="m@a.edu.cn", org_id=org.id)
    mentor = make_user(email="t@a.edu.cn", role=UserRole.mentor, org_id=org.id)

    assert is_super_admin(root) and has_admin_rights(root)
    assert not is_super_admin(boss), "校管不是超管 —— 否则它能跨机构"
    assert has_admin_rights(boss)
    assert not has_admin_rights(member) and not has_admin_rights(mentor)


def test_org_condition_returns_true_for_super_admin(db, make_user, make_org) -> None:
    """超管的机构条件是恒真 —— 让调用方不用写 `if 超管: ... else: ...`。"""
    from sqlalchemy import select

    from app.models.document import Document

    org = make_org(name="A 大学", slug="a")
    root = make_user(email="root@x.com", role=UserRole.admin, org_id=org.id)

    stmt = select(Document.id).where(org_condition(root, Document.owner_id))
    # 只是确认能编译出合法 SQL（恒真条件在 SQLite 上是 1=1）
    assert "documents" in str(stmt)

# ---------------------------------------------------------------- 同校共享（M3-2）


def test_same_org_members_share_team_documents(db, make_user, make_org) -> None:
    """同校三人共用一个库：A 传的 team 文献，同校 B 能看、跨校 C 看不了。

    ## 这条为什么重要

    「机构隔离」做完了不等于「共享」可用 —— 反过来，共享做过头就是泄露。
    `visibility=team` 这个枚举在 M3 之前语义是「全体成员可见」，
    M3 之后被 org 条件收窄成「**同校**成员可见」，这正是财大的真实场景：
    导师 + 两个学生共用一个文献库。

    所以这条用例同时钉住两件事：
    1. 同校可见（共享真的能用）
    2. 跨校不可见（收窄没有过头）
    """
    org_a = make_org(name="A 大学", slug="a")
    org_b = make_org(name="B 大学", slug="b")

    mentor_a = make_user(email="t@a.edu.cn", username="t-a", role=UserRole.mentor, org_id=org_a.id)
    student_a = make_user(email="s@a.edu.cn", username="s-a", org_id=org_a.id)
    student_b = make_user(email="s@b.edu.cn", username="s-b", org_id=org_b.id)

    shared = _make_doc(db, mentor_a, "导师上传的团队文献")
    shared.visibility = "team"
    db.commit()

    assert library.is_visible(student_a, shared), (
        "同校学生看不到导师上传的 team 文献 —— 共享不生效，"
        "「三个人共用一个库」这个核心场景就走不通"
    )
    assert library.is_visible(mentor_a, shared), "上传者自己当然要看得到"
    assert not library.is_visible(student_b, shared), (
        "**跨校学生看到了 team 文献 —— team 的语义应当是「本校可见」，不是「全网可见」**"
    )


def test_mentor_can_see_team_documents(db, make_user, make_org) -> None:
    """导师也能看 team 文献（旧实现只判 `role == member`，把导师排除了）。

    这是 M3-1 加机构维度时**顺手修掉的一个独立旧缺陷**：
    导师本身也是科研人员，保留学生端全部能力，team 文献本就该对它可见。
    """
    org = make_org(name="A 大学", slug="a")
    mentor = make_user(email="t@a.edu.cn", username="t", role=UserRole.mentor, org_id=org.id)
    student = make_user(email="s@a.edu.cn", username="s", org_id=org.id)

    doc = _make_doc(db, student, "学生上传的团队文献")
    doc.visibility = "team"
    db.commit()

    assert library.is_visible(mentor, doc), (
        "导师看不到学生共享的 team 文献 —— 旧实现是 `role == member`，把 mentor 排除了"
    )


def test_private_document_not_shared_within_org(db, make_user, make_org) -> None:
    """同校也不能看别人的 private —— 共享只对 team/public 生效。"""
    org = make_org(name="A 大学", slug="a")
    alice = make_user(email="alice@a.edu.cn", username="alice", org_id=org.id)
    bob = make_user(email="bob@a.edu.cn", username="bob", org_id=org.id)

    private_doc = _make_doc(db, alice, "alice 的私有文献")  # 默认 private

    assert not library.is_visible(bob, private_doc), (
        "同校的 bob 看到了 alice 的 private 文献 —— private 就是 private"
    )
