"""机构（学校）维度：`organizations` 表 + `users.org_id`（M3-1）。

Revision ID: 0053
Revises: 0052
Create Date: 2026-12-13

## 为什么加

`users` 表 14 个字段里没有 org/tenant，所有隔离都靠 `owner_id`。
后果是「卖给第二所大学」这件事**做不了**：两所学校的人会看到对方的文献库、
研究方向、选题方案。

而这项**越晚越贵**：

| 时机 | 代价 |
|---|---|
| 现在（8 个用户 / 337 篇） | 1 张表 + 1 个列 + 一次回填 |
| 卖给第二所学校之后 | 存量数据归属不明（分不清哪条是哪校的），且每个查询都要逐个改 |

## 为什么只给 `users` 加列，不给 `documents` 加

这是本迁移最重要的一个决定，写清理由，免得后人"顺手补上"。

**方案 A（不做）**：`documents.org_id` 冗余一份。
**方案 B（采用）**：不加列，隔离条件写成
`Document.owner_id IN (SELECT id FROM users WHERE org_id = :我的机构)`。

选 B 的三个理由：

1. **零漂移**。冗余列必须在每个插入点填对（本仓库有 2 处 `Document(...)`
   直接构造 + 1 处 `build_document`，还有测试里若干处），漏一处就是
   「这条文献跨机构可见」——**静默错，且只在生产数据里才出现**。
2. **语义明确**。方案 B 表达的是「文献属于它所有者的机构」。
   用户调岗到另一所学校时，他的文献跟着走 —— 这是能解释、能预期、
   能一句话说清的行为。冗余列反而要额外回答「用户换机构了，旧文献跟不跟」。
3. **成本可接受**。`SQLite` 上 337 行的子查询是微秒级；
   隔离条件只加在**一个函数**（`library.visible_condition`）里，
   而它已被 22 个文件复用 —— 这正是这个项目早就做对的地方。

**什么时候该改成方案 A**：单机构文献超过 10 万篇、或查询计划里出现
`SCAN documents` 且子查询成为瓶颈时。届时加列 + 回填 + 一条
「冗余列与所有者机构一致」的守卫测试即可，不是不可逆的决定。

> 同理**不给 `research_projects` 加列**：方向按 `owner_id` 归属机构。
> 已知代价：创建人调岗时方向会跟着走。对「研究方向是团队资产」这个定位不完美，
> 但比「给 5 张产出表都加冗余列」风险小得多。这条记进 `已知限制`。

## 为什么 `org_id` 在库里可空、在应用层必填

SQLite 给已有表加 `NOT NULL` 列必须 `batch_alter_table`（重建整表 + 复制数据），
而本迁移必须能在**已有 8 个用户的演示库**上跑。所以：

1. 加列 `nullable=True`
2. 插入默认机构
3. `UPDATE users SET org_id = <默认机构>`（**全部回填，不留 NULL**）
4. 应用层（`User.org_id` 的 Pydantic / 注册流程）强制非空

回填后仍有 NULL 只可能来自「绕过 ORM 直接插数据」，那属于数据事故，
由 `test_migrations_data_loss.py` 里新增的断言守住（见该文件）。

## 默认机构叫什么

`内蒙古财经大学`。理由：当前演示语料（337 篇 / 6 个方向）全部是给财大准备的，
把它标成"默认机构"比叫「示例机构」更贴近真实用途；`is_default=True` 只用于
「新用户没指定机构时落到这里」，不参与任何权限判断。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None

#: 默认机构的固定 UUID —— 写死而不是 uuid4()，理由是：
#: 回填要用它，而 `downgrade` 之后再 `upgrade` 应该落到同一个 id 上，
#: 否则测试里「往返后结构一致」会变成「往返后主键不同」，比对失去意义。
DEFAULT_ORG_ID = "00000000-0000-4000-8000-000000000001"
DEFAULT_ORG_NAME = "内蒙古财经大学"


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column(
            "slug",
            sa.String(length=64),
            nullable=True,
            comment="短标识（如 imufe），用于导出文件名与日志，不参与鉴权",
        ),
        sa.Column(
            "is_default",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
            comment="新用户未指定机构时落到这里；不参与任何权限判断",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        # 机构名唯一：两所学校同名会让「按名字找机构」变得不可靠
        sa.UniqueConstraint("name", name="uq_organizations_name"),
    )
    op.create_index("ix_organizations_slug", "organizations", ["slug"], unique=True)

    # ---- 默认机构：用 op.get_bind() 直接插，不走 ORM
    # （迁移期不能依赖应用模型，模型随时会变，而迁移必须能重现当时的结构）
    now = datetime.now(UTC)
    op.get_bind().execute(
        sa.text(
            "INSERT INTO organizations (id, name, slug, is_default, created_at, updated_at) "
            "VALUES (:id, :name, :slug, :is_default, :created_at, :updated_at)"
        ),
        {
            # SQLite 的 Uuid 列存 32 位 hex（无连字符），与全库其他表一致
            "id": DEFAULT_ORG_ID.replace("-", ""),
            "name": DEFAULT_ORG_NAME,
            "slug": "imufe",
            "is_default": True,
            "created_at": now,
            "updated_at": now,
        },
    )

    # ---- users.org_id：可空加列 → 全量回填
    with op.batch_alter_table("users") as batch:
        batch.add_column(
            sa.Column(
                "org_id",
                sa.Uuid(),
                nullable=True,
                comment="所属机构。应用层必填；库里可空是为了兼容 SQLite 原地加列",
            )
        )
        batch.create_index("ix_users_org_id", ["org_id"])

    op.get_bind().execute(
        sa.text("UPDATE users SET org_id = :org WHERE org_id IS NULL"),
        {"org": DEFAULT_ORG_ID.replace("-", "")},
    )


def downgrade() -> None:
    """降级丢掉「机构」这一层概念。

    **会丢数据**：`org_id` 列一旦删掉，「哪个用户属于哪个学校」就没了。
    但丢的是**归属关系**，不是文献/笔记/综述等业务数据 —— 那些从来没有 org 列。
    降级后回退到「单机构 + owner_id 隔离」，也就是 2026-12-12 之前的行为。
    详见 `docs/迁移编号表.md`。
    """
    with op.batch_alter_table("users") as batch:
        batch.drop_index("ix_users_org_id")
        batch.drop_column("org_id")

    op.drop_index("ix_organizations_slug", table_name="organizations")
    op.drop_table("organizations")
