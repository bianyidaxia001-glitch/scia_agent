"""文献学科字段（B9-7）。

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-09

## 三列

| 列 | 类型 | 含义 |
|---|---|---|
| `subject` | `VARCHAR(32)` NULL | 学科名（与 `OntologySpec.subject_tags` 同一套词） |
| `subject_confidence` | `FLOAT` NULL | 0–1；用户声明与标签命中记 1.0 |
| `subject_source` | `VARCHAR(16)` NULL | `declared` / `tag` / `llm` / `pending` |

## 为什么不复用 `tags`

`tags` 是**多值、无序、混着内部标记**的（`demo-seed` / `检索导入` / 关键词都在里面）。
「这篇文献属于哪个学科」是**单值判断**，还要带置信度与来源。

塞进 `tags` 会让「学科筛选」和「关键词筛选」抢同一个字段 —— 而这次改造的起因
正是「分不清 `demo-seed` 和 `临床医学` 哪个是学科」。

## 为什么全可空

- 存量 199 篇文献没有学科判断，不能给它们编一个默认值；
- `NULL` = **没判过**，`pending` = **判了但不确定**。这两件事要分开：
  前者下次运行会重判，后者要人工确认（重判大概率还是判不准）。

若给 `subject` 设 `server_default='材料科学'`，就等于把 2026-12 之前那个
错误假设固化成数据默认值 —— 那正是本批要消灭的东西。

## 为什么不加索引

199 篇的规模，学科筛选走的是全表扫描也是毫秒级。等数据量真的上来再加，
现在加只是让每次写入多维护一个索引。

## `downgrade`

三列都是可空的，`drop_column` 不涉及数据搬迁，回滚安全。
`test_migrations_reversible` 会逐级上下 24 级。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("documents") as batch:
        batch.add_column(sa.Column("subject", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("subject_confidence", sa.Float(), nullable=True))
        batch.add_column(sa.Column("subject_source", sa.String(length=16), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("documents") as batch:
        batch.drop_column("subject_source")
        batch.drop_column("subject_confidence")
        batch.drop_column("subject")
