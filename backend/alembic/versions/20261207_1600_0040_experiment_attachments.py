"""实验记录附件表 `experiment_attachments`（B5-21）。

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-07

## 为什么另开表

`document_attachments`（B3-5）的外键指向 `documents.id`，语义是「文献挂了一个文件」。
实验附件是「我这次实验的原始数据」，归属对象、生命周期、权限口径都不同。
塞进一张表要加「归属类型」判别列，于是每次查附件都要带 `where kind='document'` ——
那正是本项目在 `document_notes` 上避免过的做法。

## 三条安全口径（都落在代码而不是这张表上，但表结构要支持）

1. **独立强制下载端点** —— 不复用 `/pdf_images/{key}`（内联返回）。
   `.csv` / `.txt` 若按内容类型内联渲染，就是存储型 XSS。
2. **`nosniff`** —— 禁止浏览器猜类型。
3. **`.zip` 只存不解压** —— 读中央目录判体积与压缩比，不解压任何 member。

表结构这边对应的只有 `content_type` 与 `kind` 两列：
前者记原始类型（仅展示，不参与下载响应头），后者是给人看的标签。

## 为什么 `record_id` 是 CASCADE

记录被删时附件行一起删。但**磁盘文件不归数据库管**，
所以 `experiment.delete_record` 还要调 `clear_attachments` 清目录 —— 两件事都不能省。

## 索引

`(record_id, created_at)`：主查询「这条记录有哪些附件，按上传时间正序」。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "experiment_attachments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "record_id",
            sa.Uuid(),
            sa.ForeignKey("experiment_records.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("file_key", sa.String(length=512), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content_type", sa.String(length=128), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False, server_default="文件"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_experiment_attachments_record",
        "experiment_attachments",
        ["record_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_experiment_attachments_record", table_name="experiment_attachments")
    op.drop_table("experiment_attachments")
