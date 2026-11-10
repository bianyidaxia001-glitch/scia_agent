"""文献笔记（B-4）：把问答结论沉淀到具体文献下。

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_notes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("qa_session_id", sa.Uuid(), nullable=True),
        sa.Column("qa_message_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        # 引用以 JSON 快照存：原始分块重建后仍能自证出处
        sa.Column("citations", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["qa_session_id"], ["qa_sessions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["qa_message_id"], ["qa_messages.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_document_notes_document_id", "document_notes", ["document_id"])
    op.create_index("ix_document_notes_owner_id", "document_notes", ["owner_id"])
    op.create_index("ix_document_notes_created_at", "document_notes", ["created_at"])
    op.create_index(
        "ix_document_notes_document_owner", "document_notes", ["document_id", "owner_id"]
    )
    op.create_index(
        "ix_document_notes_owner_created", "document_notes", ["owner_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_document_notes_owner_created", table_name="document_notes")
    op.drop_index("ix_document_notes_document_owner", table_name="document_notes")
    op.drop_index("ix_document_notes_created_at", table_name="document_notes")
    op.drop_index("ix_document_notes_owner_id", table_name="document_notes")
    op.drop_index("ix_document_notes_document_id", table_name="document_notes")
    op.drop_table("document_notes")
