"""文献标注 `document_annotations`（B3-14）。

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-05

## 为什么新建一张表而不是复用 `document_notes`

`document_notes` 的定位是「一段原文 + 我的想法」，锚点是**字符偏移**（段落号 + 前后 16 字）。
标注要的是**几何位置**（第 2 页上的三个矩形）。两者的查询方式也不同：
笔记按时间流浏览，标注按页 + 位置渲染。混进一张表，列会有一半长期为空。

## 坐标口径（硬约束）

`rects` 里每个 `{x, y, w, h}` 都是**相对页面宽高的小数**（0~1）。
存像素的后果是「换个窗口宽度重新打开，标注画到隔壁那行字上」，且不报错。
细节见 `models/annotation.py` 的模块 docstring。

## 索引

- `(document_id, owner_id, page)`：主查询「这篇文献下我的标注，按页排」；
- `(owner_id, created_at)`：跨文献看「我最近的标注」。

`document_id` 上的外键带 `ondelete="CASCADE"`：删文献时标注一起没，不留孤儿行。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_annotations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("color", sa.String(length=16), nullable=False),
        # JSON：SQLite 用 TEXT、PG 用 jsonb（与 saved_searches 同一写法）
        sa.Column(
            "rects",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
        ),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        # 删文献时标注一起删：留着就是一堆指向不存在文献的孤儿行
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_document_annotations_doc_owner",
        "document_annotations",
        ["document_id", "owner_id", "page"],
    )
    op.create_index(
        "ix_document_annotations_owner_created",
        "document_annotations",
        ["owner_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_document_annotations_owner_created", table_name="document_annotations")
    op.drop_index("ix_document_annotations_doc_owner", table_name="document_annotations")
    op.drop_table("document_annotations")
