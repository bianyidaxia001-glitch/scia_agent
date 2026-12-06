"""综述整篇版本快照（B4-7）。

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-06

## 表结构

```
review_versions(
  id, review_id FK reviews.id, title, content JSON, reason, editor_id, created_at
)
```

索引 `(review_id, created_at)` —— 只按「某份综述的版本历史」查，按时间倒序。

## 为什么不存 diff

`reviews.content` 本身就是整篇 JSON，没有分节表。存 diff 要维护一套
「基准版 + 逐版补丁」的重放逻辑，而实际需求只有「回到上一次的样子」。
整篇 JSON 换来的是回滚可以一步到位，代价是每版几 KB —— 保留数量有上限
（`review_document.MAX_VERSIONS`），不会无限长。

## 为什么带 `title`

标题在 `reviews.title` 列里、不在 `content` 里，而整篇编辑可以改它。
不带的话，「回滚」会把正文还原、标题留在改过之后的版本 —— 只回滚一半。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "review_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("review_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("content", sa.JSON(), nullable=True),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("editor_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["review_id"], ["reviews.id"]),
        sa.ForeignKeyConstraint(["editor_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_review_versions_review_created",
        "review_versions",
        ["review_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_review_versions_review_created", table_name="review_versions")
    op.drop_table("review_versions")
