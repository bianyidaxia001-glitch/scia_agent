"""保存的检索 `saved_searches`（B3-6）。

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-04

## 为什么加

文献库里「金融 + 星标 + 只看未分类」这类组合是**反复要回到的视图**，
而每次都要重新点四五个控件。搜完就走的人不需要它，天天用的人每天要点一遍。

## 为什么存 `query_json` 而不是十几个列

要存的是一组**筛选条件**，而它会变：今天是 q/tag/starred，明天可能加
「年份区间」「有原文」。拆成列意味着每加一个筛选项就要加一次迁移，
而迁移是最贵的改动（要写回填、要测可逆）。

代价是没法按条件做 SQL 聚合（比如「哪些保存用了 tag=金融」）。
当前没有这个需求 —— 侧栏只显示名字与条件摘要，摘要由前端渲染。

## 「可复现的最小集」是硬约束

计划表写明：**别存整个 UI 状态**。具体到这里：
- **存**：`q` / `tag` / `starred` / `year` / `project_id` / `sort` / `order`；
- **不存**：`page`（页码不是筛选条件，存了会让「点开回到第 3 页」这种怪行为）、
  `page_size`、以及任何「当前选中了哪几行」「详情面板开着哪一篇」这类瞬时状态。

存了 `page` 的后果：用户保存时停在第 3 页，之后每次点开都从第 3 页开始，
而他明明只想看「金融类文献的第一页」。

## 唯一约束为什么在 (owner_id, name)

同一个人有两个同名「智能分类」时，侧栏里长得一模一样，点哪个都不确定。
重名直接 409 让用户改名，而不是自动加「副本 2」后缀 ——
后者会让人以为保存成功了两次。

## 应用方式

```bash
cd backend
python -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "saved_searches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        # JSON：SQLite 用 TEXT、PG 用 jsonb 由方言自动处理
        sa.Column("query_json", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    # 侧栏主查询：「我的全部保存，按创建时间」
    op.create_index("ix_saved_searches_owner", "saved_searches", ["owner_id", "created_at"])
    # 重名拦截（见模块 docstring）
    op.create_index(
        "uq_saved_searches_owner_name", "saved_searches", ["owner_id", "name"], unique=True
    )


def downgrade() -> None:
    op.drop_index("uq_saved_searches_owner_name", table_name="saved_searches")
    op.drop_index("ix_saved_searches_owner", table_name="saved_searches")
    op.drop_table("saved_searches")
