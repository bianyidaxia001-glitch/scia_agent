"""答辩模拟（P2，2026-12-16）：`defense_sets` 表。

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-16

## 为什么建表（而计划里写「无新表」）

P2 原计划写「纯 prompt + 结果页，无新表」—— 意思是**不新增业务对象**。
但生成一次的 15 条问题要能刷新还在、能多次生成各留一份、能删除，
总得有地方存。「无新表」实际落成了「一张只放结果 JSON 的小表」：
`questions` 是 JSON 数组，没有子表；`source_id` 不设 FK（源删了题集还留着）。

## 为什么 `source_id` 用 String(36) 不用 Uuid

它可能指向 `paper_drafts.id` 或 `reviews.id` 两张表之一 —— 见模块 docstring，
不设外键。存字符串避免给 ORM 一个「看起来像外键」的暗示。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "defense_sets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("source_type", sa.String(length=16), nullable=False),
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("source_title", sa.String(length=500), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("concepts", sa.JSON(), nullable=False),
        sa.Column("questions", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("prompt_version", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_defense_sets_owner_created", "defense_sets", ["owner_id", "created_at"]
    )
    op.create_index("ix_defense_sets_owner_id", "defense_sets", ["owner_id"])


def downgrade() -> None:
    op.drop_index("ix_defense_sets_owner_id", table_name="defense_sets")
    op.drop_index("ix_defense_sets_owner_created", table_name="defense_sets")
    op.drop_table("defense_sets")
