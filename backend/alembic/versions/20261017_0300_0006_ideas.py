"""科研 Idea 与反馈表（FR3.1—FR3.4）。

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ideas",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("problem", sa.Text(), nullable=True),
        sa.Column("method", sa.Text(), nullable=True),
        sa.Column("innovation", sa.Text(), nullable=True),
        sa.Column("feasibility", sa.Text(), nullable=True),
        sa.Column("resources", sa.Text(), nullable=True),
        sa.Column("risks", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=64), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("tags_text", sa.String(length=1024), nullable=False),
        sa.Column("related_docs", sa.JSON(), nullable=False),
        sa.Column("score_novelty", sa.Float(), nullable=False),
        sa.Column("score_feasibility", sa.Float(), nullable=False),
        sa.Column("score_impact", sa.Float(), nullable=False),
        sa.Column("score_compliance", sa.Float(), nullable=False),
        sa.Column("score_total", sa.Float(), nullable=False),
        sa.Column("score_reason", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("prompt_version", sa.String(length=32), nullable=True),
        sa.Column("generation_ms", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("favorites_count", sa.Integer(), nullable=False),
        sa.Column("comments_count", sa.Integer(), nullable=False),
        sa.Column("rating_count", sa.Integer(), nullable=False),
        sa.Column("rating_avg", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ideas_owner_id", "ideas", ["owner_id"])
    op.create_index("ix_ideas_status", "ideas", ["status"])
    op.create_index("ix_ideas_category", "ideas", ["category"])
    op.create_index("ix_ideas_tags_text", "ideas", ["tags_text"])
    op.create_index("ix_ideas_owner_status", "ideas", ["owner_id", "status"])

    op.create_table(
        "idea_feedbacks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("idea_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("is_favorite", sa.Boolean(), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["idea_id"], ["ideas.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_idea_feedbacks_user", "idea_feedbacks", ["user_id"])
    op.create_index(
        "uq_idea_feedbacks_idea_user", "idea_feedbacks", ["idea_id", "user_id"], unique=True
    )

    op.create_table(
        "idea_subscriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("tags_text", sa.String(length=1024), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )
    op.create_index("ix_idea_subscriptions_tags_text", "idea_subscriptions", ["tags_text"])

    op.create_table(
        "idea_pushes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("idea_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("matched_tags", sa.JSON(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["idea_id"], ["ideas.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_idea_pushes_idea", "idea_pushes", ["idea_id"])


def downgrade() -> None:
    op.drop_index("ix_idea_pushes_idea", table_name="idea_pushes")
    op.drop_table("idea_pushes")

    op.drop_index("ix_idea_subscriptions_tags_text", table_name="idea_subscriptions")
    op.drop_table("idea_subscriptions")

    op.drop_index("uq_idea_feedbacks_idea_user", table_name="idea_feedbacks")
    op.drop_index("ix_idea_feedbacks_user", table_name="idea_feedbacks")
    op.drop_table("idea_feedbacks")

    op.drop_index("ix_ideas_owner_status", table_name="ideas")
    op.drop_index("ix_ideas_tags_text", table_name="ideas")
    op.drop_index("ix_ideas_category", table_name="ideas")
    op.drop_index("ix_ideas_status", table_name="ideas")
    op.drop_index("ix_ideas_owner_id", table_name="ideas")
    op.drop_table("ideas")
