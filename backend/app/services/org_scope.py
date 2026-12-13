"""机构（学校）维度与角色判定 —— 隔离条件的**唯一来源**。

## 为什么单独一个模块

M3 之前，「能不能看」只有一个维度：`owner_id` + `visibility`（`library.visible_condition`）。
M3 加了机构之后变成两个维度，而**两个维度的组合最容易漏**：

- 只加机构、忘了保留可见性规则 → 学生的 private 文献被全校看见
- 只加可见性、忘了机构 → 两所学校互相看得到（这正是 M3 要解决的）

所以机构条件**只在这里构造一次**，其他地方一律 import。
`library.visible_condition` 是它的第一个调用方，也是最重要的一个 ——
它被 22 个文件复用，改它等于同时改列表 / 检索 / 补全 / RAG 选文 / 全局搜索。

## 「超管」与「校管」的区别只有一个：跨不跨机构

| 判定函数 | 谁为真 | 用在哪 |
|---|---|---|
| `is_super_admin` | 仅 `admin` | **系统级**操作：全局去重扫描、调度器、重建图谱、跨机构导出 |
| `has_admin_rights` | `admin` + `org_admin` | **机构内**管理：审核本校用户、看本校全部数据、删本校文献 |

**不要一律把 `role == admin` 换成 `has_admin_rights`** —— 那会让校管获得
系统级能力（比如对全库跑去重扫描，跨机构读写）。改动前先看这个函数
属于「系统级」还是「机构内」，拿不准就留在 `is_super_admin`（保守错，不会越权）。

## 为什么超管也要写机构条件（返回 `true()`）

看着像多余，其实是刻意的：调用方永远只需要 `where(org_condition(user))` 一行，
不用写 `if is_super_admin: ... else: ...`。少一个分支就少一处漏判。
"""

from __future__ import annotations

import uuid

from sqlalchemy import ColumnElement, Select, select, true
from sqlalchemy.sql.elements import True_

from app.models.user import User, UserRole

#: 有「机构内管理权」的角色
ADMIN_RIGHTS_ROLES: frozenset[str] = frozenset(
    {UserRole.admin.value, UserRole.org_admin.value}
)

#: 能跨机构看的角色（只有超管）
CROSS_ORG_ROLES: frozenset[str] = frozenset({UserRole.admin.value})


def is_super_admin(user: User) -> bool:
    """超管：能跨机构。**系统级操作只认这个。**"""
    return user.role in CROSS_ORG_ROLES


def has_admin_rights(user: User) -> bool:
    """有机构内管理权（超管 + 校管）。"""
    return user.role in ADMIN_RIGHTS_ROLES


def user_org_id(user: User) -> uuid.UUID | None:
    """取用户所属机构。

    **返回 None 时不要当成「看全部」** —— 那是超管的待遇。
    没有机构的用户（迁移异常 / 手工插的数据）应当什么都看不到，
    这由调用方用 `org_condition` 的返回值自动实现（见下）。
    """
    return getattr(user, "org_id", None)


def org_member_ids(user: User) -> Select:
    """同机构全部用户的 id 子查询。

    机构条件统一写成「资源的所有者属于我的机构」，而不是给每张资源表加冗余列。
    理由见 `alembic/versions/20261213_1600_0053_organizations.py` 的 docstring。
    """
    return select(User.id).where(User.org_id == user_org_id(user))


def org_condition(user: User, owner_col=None) -> ColumnElement[bool] | True_:
    """通用机构条件：`列 IN (同机构用户)`。

    调用方用法（`owner_col` 是该表指向 `users.id` 的列）::

        where(org_condition(user, Document.owner_id))

    - 超管 → `true()`（不限制）
    - 有机构 → `owner_col IN (SELECT id FROM users WHERE org_id = 我的机构)`
    - **没有机构 → `false()`**（什么都看不到，而不是看到全部）
    """
    if is_super_admin(user):
        return true()

    org_id = user_org_id(user)
    if org_id is None:
        # 刻意返回恒假：宁可让人看不到，也不能因为字段缺失就放开全部
        from sqlalchemy import false  # noqa: PLC0415 - 仅这一条分支需要

        return false()

    return owner_col.in_(select(User.id).where(User.org_id == org_id))


def org_admin_scope(user: User, owner_col) -> ColumnElement[bool] | True_:
    """「机构内管理权」的完整判定：有管理权 **且** 同机构。

    与 `org_condition` 的区别：这个还要求角色够。用在
    「本校任何人的数据都能改」这类地方（如校管删本校文献）。
    """
    cond = org_condition(user, owner_col)
    if not has_admin_rights(user):
        from sqlalchemy import false  # noqa: PLC0415

        return false()
    return cond


def same_org(user: User, other_org_id: uuid.UUID | None) -> bool:
    """两个机构是否相同（Python 层判定，用于「能不能操作这个用户」这类单条判断）。"""
    if is_super_admin(user):
        return True
    mine = user_org_id(user)
    return mine is not None and mine == other_org_id


__all__ = [
    "ADMIN_RIGHTS_ROLES",
    "CROSS_ORG_ROLES",
    "has_admin_rights",
    "is_super_admin",
    "org_admin_scope",
    "org_condition",
    "org_member_ids",
    "same_org",
    "user_org_id",
]
