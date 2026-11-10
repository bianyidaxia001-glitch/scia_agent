"""投稿台账 + 成果（菜单 #10 / #11）。

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-10

## 建表顺序

本迁移里 `submission_records` 引用 `paper_drafts`（0014 已建）、
`achievements` 引用 `documents`（0002 已建）与 `paper_drafts` + `experiment_records`（0014 已建）。
所有被引用表都在更早的迁移里，所以顺序没有约束，按依赖的直观顺序写即可。

Postgres 会在 `CREATE TABLE ... REFERENCES` 时校验目标存在，SQLite 不会——
一律按 Postgres 的严格程度要求自己，避免「本地能跑、上服务器报错」。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ---------- 投稿台账（#10） ----------
    op.create_table(
        "submission_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("paper_draft_id", sa.Uuid(), nullable=True),
        sa.Column("paper_title", sa.String(length=500), nullable=False),
        sa.Column("venue", sa.String(length=300), nullable=False),
        sa.Column("venue_type", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("status_raw", sa.String(length=200), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_follow_up_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status_history", sa.JSON(), nullable=False),
        sa.Column("is_archived", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["paper_draft_id"], ["paper_drafts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_submission_records_owner_id", "submission_records", ["owner_id"])
    op.create_index(
        "ix_submission_records_paper_draft_id", "submission_records", ["paper_draft_id"]
    )
    op.create_index("ix_submission_records_status", "submission_records", ["status"])
    op.create_index("ix_submission_records_created_at", "submission_records", ["created_at"])
    op.create_index(
        "ix_submission_records_submitted_at", "submission_records", ["submitted_at"]
    )
    op.create_index(
        "ix_submission_records_next_follow_up_at", "submission_records", ["next_follow_up_at"]
    )
    op.create_index(
        "ix_submission_records_owner_created", "submission_records", ["owner_id", "created_at"]
    )
    op.create_index(
        "ix_submission_records_owner_status", "submission_records", ["owner_id", "status"]
    )

    # ---------- 成果（#11） ----------
    op.create_table(
        "achievements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("paper_draft_id", sa.Uuid(), nullable=True),
        sa.Column("experiment_record_id", sa.Uuid(), nullable=True),
        sa.Column("figure_key", sa.String(length=512), nullable=True),
        sa.Column("highlights", sa.JSON(), nullable=False),
        sa.Column("include_in_ppt", sa.Boolean(), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["paper_draft_id"], ["paper_drafts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["experiment_record_id"], ["experiment_records.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_achievements_owner_id", "achievements", ["owner_id"])
    op.create_index("ix_achievements_kind", "achievements", ["kind"])
    op.create_index("ix_achievements_created_at", "achievements", ["created_at"])
    op.create_index("ix_achievements_owner_order", "achievements", ["owner_id", "display_order"])
    op.create_index("ix_achievements_owner_kind", "achievements", ["owner_id", "kind"])


def downgrade() -> None:
    op.drop_index("ix_achievements_owner_kind", table_name="achievements")
    op.drop_index("ix_achievements_owner_order", table_name="achievements")
    op.drop_index("ix_achievements_created_at", table_name="achievements")
    op.drop_index("ix_achievements_kind", table_name="achievements")
    op.drop_index("ix_achievements_owner_id", table_name="achievements")
    op.drop_table("achievements")

    op.drop_index("ix_submission_records_owner_status", table_name="submission_records")
    op.drop_index("ix_submission_records_owner_created", table_name="submission_records")
    op.drop_index("ix_submission_records_next_follow_up_at", table_name="submission_records")
    op.drop_index("ix_submission_records_submitted_at", table_name="submission_records")
    op.drop_index("ix_submission_records_created_at", table_name="submission_records")
    op.drop_index("ix_submission_records_status", table_name="submission_records")
    op.drop_index("ix_submission_records_paper_draft_id", table_name="submission_records")
    op.drop_index("ix_submission_records_owner_id", table_name="submission_records")
    op.drop_table("submission_records")
