"""简报表（FR1.4 生成 / FR1.5 审核与投递）。

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "briefs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("period", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("is_broadcast", sa.Boolean(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=True),
        sa.Column("batch_id", sa.Uuid(), nullable=True),
        sa.Column("items_count", sa.Integer(), nullable=False),
        sa.Column("top_score", sa.Float(), nullable=True),
        sa.Column("generation_ms", sa.Integer(), nullable=True),
        sa.Column("scheduled_send_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_reason", sa.String(length=500), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["group_id"], ["keyword_groups.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_briefs_status", "briefs", ["status"], unique=False)
    op.create_index("ix_briefs_owner_id", "briefs", ["owner_id"], unique=False)
    op.create_index("ix_briefs_owner_status", "briefs", ["owner_id", "status"], unique=False)
    op.create_index(
        "ix_briefs_status_schedule", "briefs", ["status", "scheduled_send_at"], unique=False
    )

    op.create_table(
        "brief_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("brief_id", sa.Uuid(), nullable=False),
        sa.Column("hit_id", sa.Uuid(), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("authors", sa.JSON(), nullable=False),
        sa.Column("venue", sa.String(length=512), nullable=True),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("doi", sa.String(length=255), nullable=True),
        sa.Column("url", sa.String(length=1024), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("abstract_snippet", sa.Text(), nullable=True),
        sa.Column("relevance_score", sa.Float(), nullable=False),
        sa.Column("recommend_reason", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["brief_id"], ["briefs.id"]),
        sa.ForeignKeyConstraint(["hit_id"], ["search_hits.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_brief_items_brief_rank", "brief_items", ["brief_id", "rank"], unique=False)

    op.create_table(
        "brief_deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("brief_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("recipient_id", sa.Uuid(), nullable=True),
        sa.Column("recipient_email", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["brief_id"], ["briefs.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_brief_deliveries_brief", "brief_deliveries", ["brief_id"], unique=False)
    op.create_index("ix_brief_deliveries_status", "brief_deliveries", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_brief_deliveries_status", table_name="brief_deliveries")
    op.drop_index("ix_brief_deliveries_brief", table_name="brief_deliveries")
    op.drop_table("brief_deliveries")

    op.drop_index("ix_brief_items_brief_rank", table_name="brief_items")
    op.drop_table("brief_items")

    op.drop_index("ix_briefs_status_schedule", table_name="briefs")
    op.drop_index("ix_briefs_owner_status", table_name="briefs")
    op.drop_index("ix_briefs_owner_id", table_name="briefs")
    op.drop_index("ix_briefs_status", table_name="briefs")
    op.drop_table("briefs")
