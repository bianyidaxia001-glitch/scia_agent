"""全局研究助理的路由日志（P8，2026-12-16）：`assistant_routes` 表。

Revision ID: 0058
Revises: 0057
Create Date: 2026-12-16

## 为什么单独一张表

`agent_runs` 只记「跑过什么」—— 未被支持的路由（分给了别的 Agent）没有 run。
而「用户问了什么、分给谁、为什么」每次都要留：调路由 / 看用户到底想要什么，全靠它。

`run_id` 不设外键：run 被清理（或管理员删）时这条路由记录仍要在，它记的是「当时怎么判的」。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assistant_routes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("agent", sa.String(length=32), nullable=False),
        sa.Column("agent_name", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("supported", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_assistant_routes_user_created", "assistant_routes", ["user_id", "created_at"]
    )
    op.create_index("ix_assistant_routes_user_id", "assistant_routes", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_assistant_routes_user_id", table_name="assistant_routes")
    op.drop_index("ix_assistant_routes_user_created", table_name="assistant_routes")
    op.drop_table("assistant_routes")
