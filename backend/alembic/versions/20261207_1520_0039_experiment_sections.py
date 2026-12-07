"""实验记录加结构化区块 `sections` 列（B5-20）。

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-07

## 为什么加

一条实验记录原来只有 `conditions` / `metrics` / `figure_refs` / `notes` 四个平铺字段。
真实做实验时这些是混着写的：目的、操作、参数、现象、数值、原始文件全塞进一段备注。
`notes` 越写越长，写完自己也找不到「上次那个参数到底改没改」。

`sections` 把它分成四层：概览（目的/假设）、过程（操作/参数）、结果（数值/对比）、
附件（图与原始数据）。每层里是若干区块。

## 为什么 `metrics` / `files` 区块不存内容

这两类是**系统块**：它们只是「在这个位置渲染记录自身的 `metrics` / `figure_refs`」。
存副本会造出两个真相 —— `metrics` 已被对比页、差距分析、图表回传三处消费，
改了一处另一处不动，而界面上看不出哪份是准的。
代价是这两类每页最多一个（多放也只是重复渲染同一份数据）。

## 为什么 NOT NULL + server_default

存量 5 条记录要能直接读出空数组。给 NULL 的话 ORM 拿到 `None`，
`for block in record.sections` 会抛 TypeError，而那时已经在序列化响应了。
表只有个位数行，全表重写的代价可以忽略。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "experiment_records",
        sa.Column("sections", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )


def downgrade() -> None:
    op.drop_column("experiment_records", "sections")
