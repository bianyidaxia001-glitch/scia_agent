"""文献笔记支持阅读摘录（加锚点与批注四个字段）。

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-02

## 为什么加

阅读器里的「摘录 → 批注 → 回到原文」这条链路此前**只存在浏览器 localStorage 里**，
后端 `document_notes` 表结构同步存在但没有任何写入路径（生产库 0 行）。

后果不是"功能缺失"，是**会弄丢用户数据**：换浏览器、清缓存、换电脑，
摘录全没 —— 而这条链路的产品承诺恰恰是"读完的摘录不丢、能追回出处"。

## 为什么是加列而不是新建表

两种笔记（问答沉淀 / 阅读摘录）都是「挂在文献下、只有作者可见、可带引用快照」，
区别只在于摘录多了定位锚点。拆表会让「我的痕迹」列表变成需要 UNION 的查询，
而那正是最常做的操作（按时间浏览全部）。

靠 `paragraph_index` 是否为空区分来源，不给 `content` 加语义：
为空 = 问答沉淀（content 是助手回答），有值 = 阅读摘录（content 是选中的原文）。

## 为什么锚点有三个字段

只存段落序号不够：文献重新解析、PDF 换版、段落合并之后序号会整体错位，
而且**不报错、只安静指错**。所以再存选中位置前 16 字与后 16 字，
序号失效时用它们做模糊重定位。

## 为什么全部 nullable、不给默认值

已有 0 行数据（`document_notes` 表空），但迁移脚本不能假设目标库是空的 ——
别的环境可能已经有问答沉淀的笔记。全部 nullable 才能让那些行原样保留，
它们的 `paragraph_index` 自然是 NULL，语义正好是「不是摘录」。

## 应用方式

```bash
cd backend
python -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 原地加列，不重建表。SQLite 支持 ADD COLUMN（纯加列、无默认值时无需 batch）。
    op.add_column("document_notes", sa.Column("paragraph_index", sa.Integer(), nullable=True))
    op.add_column("document_notes", sa.Column("anchor_before", sa.String(length=64), nullable=True))
    op.add_column("document_notes", sa.Column("anchor_after", sa.String(length=64), nullable=True))
    op.add_column("document_notes", sa.Column("comment", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("document_notes", "comment")
    op.drop_column("document_notes", "anchor_after")
    op.drop_column("document_notes", "anchor_before")
    op.drop_column("document_notes", "paragraph_index")
