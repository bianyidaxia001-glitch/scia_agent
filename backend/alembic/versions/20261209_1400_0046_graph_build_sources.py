"""建图记录补来源与本体分布（B9-8）。

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-09

## 两列 JSON

| 列 | 内容 | 用途 |
|---|---|---|
| `sources` | `{"lexicon": 186, "llm": 24, "merged": 3}` | 模型贡献了多少节点 |
| `ontologies` | `{"additive": 91, "corporate_finance": 107, "generic": 1}` | 这次用了哪几套本体 |

## 为什么记在构建记录上，不每次从 `graph_entities` 现算

图谱是**整体重建**的，现算只能看到「当前」分布，看不到历史。
要回答「加了 LLM 抽取之后模型贡献了多少节点」，必须按次留存 ——
这正是判断 B9 改造有没有真效果的依据。

`ontologies` 那一列尤其重要：它能直接回答「第三学科有没有真的进 generic」。
没有它的话，只能翻日志。

## 为什么是 JSON 而不是固定列

来源种类会增（将来可能有 `hybrid`），本体种类更会增（B9-14 每加一个学科就多一个）。
固定列每加一种就要改表；JSON 不用。

查询需求很弱：这两个数只在「看这次建图报告」时用，不做聚合统计 ——
真要做聚合，`graph_entities.source` 上有索引，走那边。

## 为什么 nullable

历史 6 条构建记录没有这两个字段，给 `{}` 会假装「当时真的统计过、结果是空的」。
`NULL` 才是诚实的：那时没这个能力。

## 计划表里写过「并进 0044 一次迁移」

`docs/B9_学科本体泛化.md` 的 B9-8 行原写「若要加列，并进 B9-6 的 `0044` 一次迁移，
不要开两支」。实际没做到 —— B9-6 已先行提交（用户指定先做不重抽），
那时还没有 B9-8 的字段设计。所以只能开 `0046`。

这不是理想的，但比「为了少一支迁移而把已提交的 0044 改写」安全 ——
重写已提交的迁移会让已升级过的库无法回滚。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("graph_builds") as batch:
        batch.add_column(sa.Column("sources", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("ontologies", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("graph_builds") as batch:
        batch.drop_column("ontologies")
        batch.drop_column("sources")
