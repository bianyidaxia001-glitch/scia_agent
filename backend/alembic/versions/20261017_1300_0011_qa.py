"""知识库问答助手表（RAG QA）。

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "qa_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column("message_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_qa_sessions_owner_id", "qa_sessions", ["owner_id"])
    op.create_index("ix_qa_sessions_created_at", "qa_sessions", ["created_at"])
    op.create_index("ix_qa_sessions_owner_created", "qa_sessions", ["owner_id", "created_at"])

    op.create_table(
        "qa_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("citations", sa.JSON(), nullable=False),
        sa.Column("retrieval", sa.JSON(), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("prompt_version", sa.String(length=32), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["qa_sessions.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_qa_messages_session_id", "qa_messages", ["session_id"])
    op.create_index("ix_qa_messages_created_at", "qa_messages", ["created_at"])
    op.create_index("ix_qa_messages_session_created", "qa_messages", ["session_id", "created_at"])


def downgrade() -> None:
    op.drop_table("qa_messages")
    op.drop_table("qa_sessions")
