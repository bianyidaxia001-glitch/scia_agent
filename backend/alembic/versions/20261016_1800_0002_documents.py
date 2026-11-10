"""文献库表（FR2.1 / FR2.2 / FR2.4）。

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("authors", sa.JSON(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("venue", sa.String(length=512), nullable=True),
        sa.Column("doi", sa.String(length=255), nullable=True),
        sa.Column("abstract", sa.Text(), nullable=True),
        sa.Column("keywords", sa.JSON(), nullable=False),
        sa.Column("url", sa.String(length=1024), nullable=True),
        sa.Column("source_type", sa.String(length=16), nullable=False),
        sa.Column("metadata_confidence", sa.Float(), nullable=True),
        sa.Column("file_key", sa.String(length=512), nullable=True),
        sa.Column("file_name", sa.String(length=255), nullable=True),
        sa.Column("file_size", sa.Integer(), nullable=True),
        sa.Column("file_sha256", sa.String(length=64), nullable=True),
        sa.Column("dedup_key", sa.String(length=512), nullable=False),
        sa.Column("title_key", sa.String(length=512), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("tags_text", sa.String(length=1024), nullable=False),
        sa.Column("is_starred", sa.Boolean(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("visibility", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index("ix_documents_title", "documents", ["title"], unique=False)
    op.create_index("ix_documents_year", "documents", ["year"], unique=False)
    op.create_index("ix_documents_doi", "documents", ["doi"], unique=False)
    op.create_index("ix_documents_file_sha256", "documents", ["file_sha256"], unique=False)
    op.create_index("ix_documents_dedup_key", "documents", ["dedup_key"], unique=False)
    op.create_index("ix_documents_title_key", "documents", ["title_key"], unique=False)
    op.create_index("ix_documents_tags_text", "documents", ["tags_text"], unique=False)
    op.create_index("ix_documents_owner_id", "documents", ["owner_id"], unique=False)
    op.create_index("ix_documents_visibility", "documents", ["visibility"], unique=False)
    op.create_index(
        "ix_documents_visibility_starred",
        "documents",
        ["visibility", "is_starred"],
        unique=False,
    )
    # 同一上传者对同一文献仅保留一条（自动去重）
    op.create_index(
        "uq_documents_owner_dedup",
        "documents",
        ["owner_id", "dedup_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_documents_owner_dedup", table_name="documents")
    op.drop_index("ix_documents_visibility_starred", table_name="documents")
    op.drop_index("ix_documents_visibility", table_name="documents")
    op.drop_index("ix_documents_owner_id", table_name="documents")
    op.drop_index("ix_documents_tags_text", table_name="documents")
    op.drop_index("ix_documents_title_key", table_name="documents")
    op.drop_index("ix_documents_dedup_key", table_name="documents")
    op.drop_index("ix_documents_file_sha256", table_name="documents")
    op.drop_index("ix_documents_doi", table_name="documents")
    op.drop_index("ix_documents_year", table_name="documents")
    op.drop_index("ix_documents_title", table_name="documents")
    op.drop_table("documents")
