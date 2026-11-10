"""检索配置与检索日志表（FR1.1 / FR1.2）。

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "keyword_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("keywords", sa.JSON(), nullable=False),
        sa.Column("synonyms", sa.JSON(), nullable=False),
        sa.Column("boolean_logic", sa.String(length=8), nullable=False),
        sa.Column("authors", sa.JSON(), nullable=False),
        sa.Column("venues", sa.JSON(), nullable=False),
        sa.Column("year_from", sa.Integer(), nullable=True),
        sa.Column("year_to", sa.Integer(), nullable=True),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("schedule", sa.String(length=16), nullable=False),
        sa.Column("is_shared", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_keyword_groups_owner_id", "keyword_groups", ["owner_id"], unique=False)
    op.create_index(
        "uq_keyword_groups_owner_name", "keyword_groups", ["owner_id", "name"], unique=True
    )

    op.create_table(
        "search_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("triggered_by", sa.Uuid(), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("applied_filters", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("result_count", sa.Integer(), nullable=False),
        sa.Column("new_count", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("field_completeness", sa.JSON(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["group_id"], ["keyword_groups.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_search_runs_batch", "search_runs", ["batch_id"], unique=False)
    op.create_index(
        "ix_search_runs_group_source", "search_runs", ["group_id", "source"], unique=False
    )

    op.create_table(
        "search_hits",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("doi", sa.String(length=255), nullable=True),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("authors", sa.JSON(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("venue", sa.String(length=512), nullable=True),
        sa.Column("abstract", sa.Text(), nullable=True),
        sa.Column("url", sa.String(length=1024), nullable=True),
        sa.Column("relevance_score", sa.Float(), nullable=False),
        sa.Column("score_reason", sa.String(length=512), nullable=True),
        sa.Column("dedup_key", sa.String(length=512), nullable=False),
        sa.Column("library_duplicate", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["group_id"], ["keyword_groups.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["search_runs.id"]),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_search_hits_run", "search_hits", ["run_id"], unique=False)
    op.create_index(
        "ix_search_hits_group_dedup", "search_hits", ["group_id", "dedup_key"], unique=False
    )
    op.create_index("ix_search_hits_dedup_key", "search_hits", ["dedup_key"], unique=False)
    op.create_index("ix_search_hits_state", "search_hits", ["state"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_search_hits_state", table_name="search_hits")
    op.drop_index("ix_search_hits_dedup_key", table_name="search_hits")
    op.drop_index("ix_search_hits_group_dedup", table_name="search_hits")
    op.drop_index("ix_search_hits_run", table_name="search_hits")
    op.drop_table("search_hits")

    op.drop_index("ix_search_runs_group_source", table_name="search_runs")
    op.drop_index("ix_search_runs_batch", table_name="search_runs")
    op.drop_table("search_runs")

    op.drop_index("uq_keyword_groups_owner_name", table_name="keyword_groups")
    op.drop_index("ix_keyword_groups_owner_id", table_name="keyword_groups")
    op.drop_table("keyword_groups")
