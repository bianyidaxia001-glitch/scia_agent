"""文献集合（M1-1，2026-12-19）：`collections` + `collection_documents` 两张表。

Revision ID: 0059
Revises: 0058
Create Date: 2026-12-19

## 两张表

- `collections`：集合树。`parent_id` 自引用（NULL = 根）；`owner_id` 归属某个人。
- `collection_documents`：多对多关联 + 唯一约束 `(collection_id, document_id)`（加入幂等）。

## 为什么没有数据库唯一索引 `(owner_id, parent_id, name)`

SQLite 的唯一索引里 NULL 互不相等 —— 根集合（parent_id IS NULL）重名拦不住。
所以同名校验统一在 `services/collection.py` 做（409 `COLLECTION_NAME_TAKEN`），
这里只建普通索引 `(owner_id, parent_id, sort_order)` 给「取一棵树」用。

## downgrade

删两张表（先关联表后集合表）。**不动 `documents`**：删集合不删文献。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "collections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["parent_id"], ["collections.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_collections_owner_id", "collections", ["owner_id"])
    op.create_index(
        "ix_collections_owner_parent", "collections", ["owner_id", "parent_id", "sort_order"]
    )

    op.create_table(
        "collection_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("collection_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["collection_id"], ["collections.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_collection_documents",
        "collection_documents",
        ["collection_id", "document_id"],
        unique=True,
    )
    op.create_index(
        "ix_collection_documents_document", "collection_documents", ["document_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_collection_documents_document", table_name="collection_documents")
    op.drop_index("uq_collection_documents", table_name="collection_documents")
    op.drop_table("collection_documents")
    op.drop_index("ix_collections_owner_parent", table_name="collections")
    op.drop_index("ix_collections_owner_id", table_name="collections")
    op.drop_table("collections")
