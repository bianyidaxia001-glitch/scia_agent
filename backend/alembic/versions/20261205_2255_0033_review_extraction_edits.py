"""综述抽取表的「单元格修改记录」（B4-2）。

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-05

## 为什么单独一张表，不写进 `reviews.content`

`reviews.content` 是生成的**快照**：它回答「模型当时抽到了什么」。
用户的修改是另一件事 —— 回答「谁在什么时候把它改成了什么」。

混在一起的后果很具体：
- 想复原「模型原本抽的是什么」就没了依据（覆盖即丢失）；
- 「有修改记录」只能变成一句 `edited: true`，说不出改了哪几格、改了几次；
- 重新生成会整块覆盖 `content`，手工修改**连同记录一起消失**，
  而这是最需要留痕的时刻。

所以：`content.extraction_table` 存**当前**单元格，这张表存**过程**。
两边都保留 `original_text`（首次修改前的值）与 `keys`（原抽取依据），
即使重新生成也能从这张表里查到「上一版人工改过哪里」。

## 为什么快照 `document_title` 而不只存 document_id

文献可能被删。删了之后再看修改记录，只剩一串 uuid 等于没有记录。
标题是 512 字符的快照，不跟随文献改名 —— 记录的是「当时改的是哪篇」。

## 索引

只按 `review_id` 查（打开一份综述的「修改记录」），按时间倒序。
`(review_id, created_at)` 一个联合索引够用，不额外建 `document_id` 单列索引
—— 没有「按文献查修改」这个入口。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "review_extraction_edits",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("review_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("document_title", sa.String(length=512), nullable=False),
        sa.Column("dimension", sa.String(length=64), nullable=False),
        sa.Column("old_text", sa.Text(), nullable=False),
        sa.Column("new_text", sa.Text(), nullable=False),
        sa.Column("old_status", sa.String(length=20), nullable=False),
        sa.Column("new_status", sa.String(length=20), nullable=False),
        sa.Column("editor_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["review_id"], ["reviews.id"]),
        sa.ForeignKeyConstraint(["editor_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_review_extraction_edits_review_created",
        "review_extraction_edits",
        ["review_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_review_extraction_edits_review_created", table_name="review_extraction_edits"
    )
    op.drop_table("review_extraction_edits")
