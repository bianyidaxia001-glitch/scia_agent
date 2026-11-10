"""知识库问答：附件上传与自动标题（RAG QA 增强）。

Revision ID: 0012
Revises: 0011
Create Date: 2026-10-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 会话标题改由 AI 依据对话主题自动生成，title_source 如实标注来源
    op.add_column(
        "qa_sessions",
        sa.Column("title_source", sa.String(length=16), nullable=False, server_default="pending"),
    )

    op.create_table(
        "qa_attachments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_key", sa.String(length=512), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("text_source", sa.String(length=16), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["qa_sessions.id"]),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_qa_attachments_session_id", "qa_attachments", ["session_id"])
    op.create_index("ix_qa_attachments_owner_id", "qa_attachments", ["owner_id"])
    op.create_index("ix_qa_attachments_created_at", "qa_attachments", ["created_at"])
    op.create_index(
        "ix_qa_attachments_session_created", "qa_attachments", ["session_id", "created_at"]
    )

    op.create_table(
        "qa_attachment_chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("attachment_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("text_search", sa.Text(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["attachment_id"], ["qa_attachments.id"]),
        sa.ForeignKeyConstraint(["session_id"], ["qa_sessions.id"]),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_qa_attachment_chunks_attachment_id", "qa_attachment_chunks", ["attachment_id"]
    )
    op.create_index("ix_qa_attachment_chunks_session_id", "qa_attachment_chunks", ["session_id"])
    op.create_index("ix_qa_attachment_chunks_owner_id", "qa_attachment_chunks", ["owner_id"])
    op.create_index("ix_qa_attachment_chunks_session", "qa_attachment_chunks", ["session_id"])
    op.create_index(
        "uq_qa_attachment_chunks_index",
        "qa_attachment_chunks",
        ["attachment_id", "chunk_index"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("qa_attachment_chunks")
    op.drop_table("qa_attachments")
    op.drop_column("qa_sessions", "title_source")
