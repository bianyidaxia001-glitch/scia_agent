"""实验记录加修改留痕 `revisions` 列（B5-22）。

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-07

## 为什么加

一条实验记录会被反复改：补指标、改状态、调工艺条件、勾步骤。
原本改完只有 `updated_at` 变了 —— 用户第二天打开，看到数字和自己记的不一样，
**没有任何办法知道是谁、什么时候、改了哪一项**。

`revisions` 就是那个「谁动了什么」的薄记录。

## 为什么只存字段名不存快照

一条记录改 30 次、每次存全量快照，这一列会长到几百 KB，而读它时只看最新几条。
更关键的是**快照会引出「恢复到第 7 版」**这种需求，那就变成一套版本控制系统，
而这里要回答的只是「上次谁改了什么」。

想看「原来是啥」——实验数据改错了应该重测，不该从历史恢复一个旧值
（否则你分不清手里的数据是哪一版）。

## 为什么不复用 `audit_logs`

审计的粒度是**请求**，不是字段。用户在编辑弹窗改了标题与指标是一次请求，
审计里只有一行，看不出改了哪几项。两份记录的读者（管理员 vs 实验本人）
与保留期都不同，合并会让两边都不好用。

## `steps` / `sections` 用同一个 PATCH 写

所以它们的变更也走同一条留痕路径，不需要各自再加一列。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # NOT NULL + server_default：存量 5 条记录要能直接读出空数组。
    # 给 NULL 的话 ORM 拿到 None，`for row in record.revisions` 直接 TypeError，
    # 而那时已经在序列化响应了。
    op.add_column(
        "experiment_records",
        sa.Column("revisions", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )


def downgrade() -> None:
    op.drop_column("experiment_records", "revisions")
