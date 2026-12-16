"""开题报告组装（P3，2026-12-16）：`proposal_reports` 表。

Revision ID: 0057
Revises: 0056
Create Date: 2026-12-16

## 为什么是快照表

一份开题报告 = 选一个选题方案（必）+ 可选研究方案 + 可选综述 + 手填进度 → 拼 7 章。
存**拼好的文本快照**（sections / references 两个 JSON）而不存「来源 id 的组合」：
源材料改了（比如综述重新生成过），已经交出去的那份报告不该跟着变。

`topic_plan_id` / `idea_id` / `review_id` 都用 String(36) 且不设外键：
源被删了，这份报告仍要能读（它有 title 快照）。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "proposal_reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("topic_plan_id", sa.String(length=36), nullable=False),
        sa.Column("topic_plan_title", sa.String(length=500), nullable=False),
        sa.Column("idea_id", sa.String(length=36), nullable=True),
        sa.Column("idea_title", sa.String(length=500), nullable=True),
        sa.Column("review_id", sa.String(length=36), nullable=True),
        sa.Column("review_title", sa.String(length=500), nullable=True),
        sa.Column("schedule_text", sa.Text(), nullable=True),
        sa.Column("sections", sa.JSON(), nullable=False),
        sa.Column("references", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_proposal_reports_owner_created",
        "proposal_reports",
        ["owner_id", "created_at"],
    )
    op.create_index("ix_proposal_reports_owner_id", "proposal_reports", ["owner_id"])


def downgrade() -> None:
    op.drop_index("ix_proposal_reports_owner_id", table_name="proposal_reports")
    op.drop_index("ix_proposal_reports_owner_created", table_name="proposal_reports")
    op.drop_table("proposal_reports")
