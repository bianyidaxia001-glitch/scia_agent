"""实验记录 + 论文草稿与章节 + 选题方案（菜单 #6 / #9 / #1 的表结构）。

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-10

## 号段约定（三人并行开发必须遵守）

    0014-0015  组长（本次）
    0016-0017  组员 A
    0018-0020  组员 B
    0021-0023  组长收口

手写 `--rev-id`，不用 `--autogenerate`：后者会生成随机 id（如 `a1b2c3d4e5f6`），
破坏现有的 `0001..0013` 编号风格，也无法用号段判断归属。

## 为什么 topic_plans 放在本迁移而不是 0015

`experiment_records.topic_plan_id` 和 `paper_drafts.topic_plan_id` 都指向 `topic_plans`。
- SQLite 建表时不校验外键目标是否存在，所以「先建引用方、后建被引用方」在 SQLite 上能跑过；
- 但 PostgreSQL（docker-compose 里那套）在 `CREATE TABLE ... REFERENCES` 时会**立即校验**目标表存在，
  顺序反了直接报错。

SQLite 又不支持 `ALTER TABLE ... ADD CONSTRAINT FOREIGN KEY`（实测 syntax error），
所以「先建表、后补外键」这条路走不通。

结论：**被引用的表必须先进**。建表顺序：
    （本迁移）topic_plans → experiment_records → paper_drafts → paper_sections
    （0015）  submission_records → achievements
在 SQLite 和 Postgres 上都成立。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ---------- 选题方案（#1）—— 必须最先建，后面两张表引用它 ----------
    op.create_table(
        "topic_plans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("research_direction", sa.String(length=500), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("dimensions", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("attributes", sa.JSON(), nullable=False),
        sa.Column("needs_verification", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("generation_meta", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_topic_plans_owner_id", "topic_plans", ["owner_id"])
    op.create_index("ix_topic_plans_batch_id", "topic_plans", ["batch_id"])
    op.create_index("ix_topic_plans_status", "topic_plans", ["status"])
    op.create_index("ix_topic_plans_created_at", "topic_plans", ["created_at"])
    op.create_index("ix_topic_plans_owner_batch", "topic_plans", ["owner_id", "batch_id"])
    op.create_index("ix_topic_plans_owner_status", "topic_plans", ["owner_id", "status"])

    # ---------- 实验记录（#6 左栏） ----------
    op.create_table(
        "experiment_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("topic_plan_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("conditions", sa.JSON(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("metrics_key", sa.JSON(), nullable=False),
        sa.Column("figure_refs", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["topic_plan_id"], ["topic_plans.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_experiment_records_owner_id", "experiment_records", ["owner_id"])
    op.create_index("ix_experiment_records_status", "experiment_records", ["status"])
    op.create_index("ix_experiment_records_created_at", "experiment_records", ["created_at"])
    op.create_index(
        "ix_experiment_records_owner_created", "experiment_records", ["owner_id", "created_at"]
    )
    op.create_index(
        "ix_experiment_records_owner_status", "experiment_records", ["owner_id", "status"]
    )

    # ---------- 论文草稿（#9） ----------
    op.create_table(
        "paper_drafts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("topic_plan_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("target_venue", sa.String(length=300), nullable=True),
        sa.Column("citation_pool", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["topic_plan_id"], ["topic_plans.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_paper_drafts_owner_id", "paper_drafts", ["owner_id"])
    op.create_index("ix_paper_drafts_status", "paper_drafts", ["status"])
    op.create_index("ix_paper_drafts_created_at", "paper_drafts", ["created_at"])
    op.create_index("ix_paper_drafts_owner_created", "paper_drafts", ["owner_id", "created_at"])
    op.create_index("ix_paper_drafts_owner_status", "paper_drafts", ["owner_id", "status"])

    # ---------- 论文章节（#9） ----------
    op.create_table(
        "paper_sections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("draft_id", sa.Uuid(), nullable=False),
        sa.Column("section_kind", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("generation_meta", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["draft_id"], ["paper_drafts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        # 同一篇论文下章节顺序唯一，否则渲染顺序不确定
        sa.UniqueConstraint("draft_id", "order_index", name="uq_paper_sections_draft_order"),
    )
    op.create_index("ix_paper_sections_draft_id", "paper_sections", ["draft_id"])
    op.create_index("ix_paper_sections_section_kind", "paper_sections", ["section_kind"])
    op.create_index(
        "ix_paper_sections_draft_order", "paper_sections", ["draft_id", "order_index"]
    )


def downgrade() -> None:
    # 反向：先删引用方，最后删被引用的 topic_plans
    op.drop_index("ix_paper_sections_draft_order", table_name="paper_sections")
    op.drop_index("ix_paper_sections_section_kind", table_name="paper_sections")
    op.drop_index("ix_paper_sections_draft_id", table_name="paper_sections")
    op.drop_table("paper_sections")

    op.drop_index("ix_paper_drafts_owner_status", table_name="paper_drafts")
    op.drop_index("ix_paper_drafts_owner_created", table_name="paper_drafts")
    op.drop_index("ix_paper_drafts_created_at", table_name="paper_drafts")
    op.drop_index("ix_paper_drafts_status", table_name="paper_drafts")
    op.drop_index("ix_paper_drafts_owner_id", table_name="paper_drafts")
    op.drop_table("paper_drafts")

    op.drop_index("ix_experiment_records_owner_status", table_name="experiment_records")
    op.drop_index("ix_experiment_records_owner_created", table_name="experiment_records")
    op.drop_index("ix_experiment_records_created_at", table_name="experiment_records")
    op.drop_index("ix_experiment_records_status", table_name="experiment_records")
    op.drop_index("ix_experiment_records_owner_id", table_name="experiment_records")
    op.drop_table("experiment_records")

    op.drop_index("ix_topic_plans_owner_status", table_name="topic_plans")
    op.drop_index("ix_topic_plans_owner_batch", table_name="topic_plans")
    op.drop_index("ix_topic_plans_created_at", table_name="topic_plans")
    op.drop_index("ix_topic_plans_status", table_name="topic_plans")
    op.drop_index("ix_topic_plans_batch_id", table_name="topic_plans")
    op.drop_index("ix_topic_plans_owner_id", table_name="topic_plans")
    op.drop_table("topic_plans")
