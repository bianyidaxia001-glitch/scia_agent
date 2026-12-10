"""讲解稿记录「这一版是从哪几条材料写的」（A5）。

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-10

## 为什么需要这一列

A5 给组会讲解稿加了第三条起稿路径：**用户勾选实验记录与文献**，
不再只从成果看板取。这带来一个之前不存在的问题：

> 三个月后回看这份稿子，它到底是根据哪几条材料写的？

旧路径不需要回答这个 —— 素材就是看板里那些成果，看板还在就能反推。
新路径的材料是**用户临时勾选的**，勾完就散了，没有别的记录。

## 为什么存字符串快照，不存 id 外键

| 存法 | 三个月后 | 材料被删后 |
|---|---|---|
| 存 id（JSON 数组） | 要 join 4 张表才知道是什么 | 变成一串孤儿 uuid |
| **存快照（本列）** | 直接读 | **仍然读得出当时的依据** |

这正是"存快照而不是存引用"的意义：讲解稿是**那一刻的产物**，
它的依据也应当固定在那一天，而不是跟着库一起变动。

代价是材料改名后快照不会更新。这是可接受的 —— 它回答的是
"当时据什么写的"，不是"现在那条叫什么"。

## 为什么 nullable

历史版本（B5-25 之后到 A5 之前）没有这个信息，给 `[]` 会假装
「当时确实有来源、只是没记」。`NULL` 才是诚实的：那时这个能力不存在。

读取侧据此区分：`null` → 不显示来源区块；`[]` → 显示"来源未记录"；
非空 → 逐条列出。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("achievement_scripts") as batch:
        batch.add_column(sa.Column("sources", sa.JSON(), nullable=True))


def downgrade() -> None:
    # 降级丢掉的是「这一版据什么写的」—— 无法从其它表恢复
    # （材料勾选不留痕）。与 0044–0046 同类：结构可逆、数据不可逆。
    # 详见 docs/迁移编号表.md §9。
    with op.batch_alter_table("achievement_scripts") as batch:
        batch.drop_column("sources")
