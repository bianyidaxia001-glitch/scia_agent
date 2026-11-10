"""图谱人工锁定与合并映射（FR5.3 增强）。

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 实体：人工锁定标记（重建图谱时保留）
    op.add_column(
        "graph_entities",
        sa.Column("locked", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("graph_entities", sa.Column("lock_note", sa.String(length=255), nullable=True))
    op.create_index("ix_graph_entities_locked", "graph_entities", ["locked"])

    # 关系：人工维护标记（重建图谱时按端点名称重新挂载后保留）
    op.add_column(
        "graph_relations",
        sa.Column("locked", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_graph_relations_locked", "graph_relations", ["locked"])

    # 合并映射：按「类型 + 归一化名称」记录，重建后仍可解析
    op.create_table(
        "graph_merge_mappings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entity_type", sa.String(length=24), nullable=False),
        sa.Column("source_normalized_name", sa.String(length=256), nullable=False),
        sa.Column("source_display_name", sa.String(length=256), nullable=False),
        sa.Column("target_normalized_name", sa.String(length=256), nullable=False),
        sa.Column("target_display_name", sa.String(length=256), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("note", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_graph_merge_source",
        "graph_merge_mappings",
        ["entity_type", "source_normalized_name"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("graph_merge_mappings")
    op.drop_index("ix_graph_relations_locked", table_name="graph_relations")
    op.drop_column("graph_relations", "locked")
    op.drop_index("ix_graph_entities_locked", table_name="graph_entities")
    op.drop_column("graph_entities", "lock_note")
    op.drop_column("graph_entities", "locked")
