"""文献矩阵（P1，2026-12-16）：`doc_matrices` 表。

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-16

## 为什么是独立表而不是复用 `reviews.content.extraction_table`

综述那张抽取表是「生成综述」的副产物，要先生成综述（1–2 分钟）才有；
而「写综述前先把 10 篇做成对照表」不需要综述正文。独立表 = 可以单独生成、
单独改名、单独删除。

`rows` / `dimensions` 用 JSON 列而不是子表：
行 = 文献、格 = 文本 + 状态，没有跨行的查询需求（没有「找出所有方法=xx 的行」），
按文档整体读写，与 `reviews.content` 的存法一致。

状态值 `generating / ready / failed` 用 String(16) + 服务层校验，
与 `jobs.status` 同一口径（SQLite 不支持 enum）。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "doc_matrices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("doc_count", sa.Integer(), nullable=False),
        sa.Column("dimensions", sa.JSON(), nullable=False),
        sa.Column("rows", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("prompt_version", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_doc_matrices_owner_created", "doc_matrices", ["owner_id", "created_at"]
    )
    op.create_index("ix_doc_matrices_owner_id", "doc_matrices", ["owner_id"])


def downgrade() -> None:
    op.drop_index("ix_doc_matrices_owner_id", table_name="doc_matrices")
    op.drop_index("ix_doc_matrices_owner_created", table_name="doc_matrices")
    op.drop_table("doc_matrices")
