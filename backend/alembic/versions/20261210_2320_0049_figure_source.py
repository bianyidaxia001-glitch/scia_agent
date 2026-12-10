"""图库条目记得「从哪张实验数据出的图」（D1）。

Revision ID: 0049
Revises: 0048
Create Date: 2026-12-10

## 为什么需要这两列

D1 让实验记录可以一键出图存进图库。存进去之后有一个之前不存在的问题：

> 实验数据改了，图库里那张图还是旧的 —— 但**看不出来它是旧的**。

图库里存的是一张 PNG 快照，它不会跟着数据变。所以需要：
1. `source_id` —— 这张图来自哪条实验记录（用来复查、用来判断归属）；
2. `chart_spec` —— 出图时的完整参数与数据点快照，用来判断「现在还是不是那份数据」。

## 为什么 `source_id` 不加外键

图库的既有边界是「图只在用户手点时删除，不自动删」（见
`models/library_figure.py` 的 docstring）。加了 `ondelete=CASCADE` 的话，
删一条实验记录会顺带删掉图库里已经插进论文的那张图 —— 那正是那条边界
要防的事情。加 `SET NULL` 也不行：SQLite 的 SQLite 外键在 batch 迁移里
行为不一致，而这一列本来就允许为空（旧图、上传图都没有来源）。

所以只存 id 不加约束。读不到来源记录时**不报错**，只在界面上不显示
「重算」入口 —— 「来源没了但图还在」是正确状态，不是异常。

## `chart_spec` 存什么

```json
{
  "x_key": "激光功率",
  "y_key": "致密度",
  "kind": "scatter",
  "series": [{"record_id": "...", "title": "...", "x": 200, "y": 99.2}]
}
```

`series` 是**生成时刻的数据快照**。判断「数据已变」靠它：现算一遍当前数据，
与快照逐点比对，不一致就是 stale。这样不需要额外存 hash 列，
也不会出现「hash 一致但数据变了」的哈希碰撞问题（浮点数场景下这并非理论问题）。

## 为什么 nullable

`upload` / `chart` / `composite` 三种来源都没有这两列的值。
给 `{}` 会假装「这一版确实有出图参数、只是空」，`NULL` 才是诚实的。
读取侧据此区分：`null` → 不显示重算入口；非空 → 可判断 stale。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("library_figures") as batch:
        batch.add_column(sa.Column("source_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("chart_spec", sa.JSON(), nullable=True))
        # 「这条实验出过哪些图」是重算入口的主查询，按 source_id 建索引。
        # 不建的话每次列表都要全表扫 owner 的图再在 Python 里过滤。
        batch.create_index("ix_library_figures_source", ["source_id"], unique=False)


def downgrade() -> None:
    # 降级丢掉的是「这张图来自哪次实验、依据什么数据」—— 无法从其它表恢复。
    # 与 0044–0048 同类：结构可逆、数据不可逆。详见 docs/迁移编号表.md §9。
    with op.batch_alter_table("library_figures") as batch:
        batch.drop_index("ix_library_figures_source")
        batch.drop_column("chart_spec")
        batch.drop_column("source_id")
