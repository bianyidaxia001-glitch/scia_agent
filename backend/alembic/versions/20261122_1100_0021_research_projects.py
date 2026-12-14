"""研究项目（文献库按研究方向分区）。

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-22

## 为什么加

需求方 2026-11-22：「不要把所有文献都存在一个数据库中，要根据研究方向分类起来」。
落地为逻辑分区：新建 `research_projects`，`documents` 加一列 `project_id`。

## 为什么只加列、不加数据库级外键约束

`documents` 表有 10 个索引、多个 JSON 列、198 行数据。SQLite 下给已有表加外键
约束必须 `batch_alter_table`（重建整张表并复制数据），风险大、收益小：
SQLite 默认 `PRAGMA foreign_keys=OFF`，加了也不会强制。

所以：
- 迁移只做 `ADD COLUMN project_id` + 建索引（原地加列，不重建表）
- 「删方向时文献退回未分类」的置空逻辑写在 `project_service.delete_project`，
  应用层显式执行 —— 可被测试守住，换 PostgreSQL 行为也一致

模型层仍保留 `ForeignKey("research_projects.id")` 声明：ORM 关系需要它，
PostgreSQL 环境也能拿到约束检查（Alembic 后续可单独补约束迁移）。

## 应用方式

```bash
cd backend
python -m alembic upgrade head
```
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "research_projects",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("subject", sa.String(32), nullable=False, server_default="other"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("color", sa.String(16), nullable=False, server_default="#2563eb"),
        sa.Column(
            "is_archived", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "uq_research_projects_owner_name",
        "research_projects",
        ["owner_id", "name"],
        unique=True,
    )
    op.create_index(
        "ix_research_projects_owner_archived",
        "research_projects",
        ["owner_id", "is_archived"],
    )
    op.create_index(
        "ix_research_projects_owner_id", "research_projects", ["owner_id"]
    )

    # documents 加归属列：可空（历史数据与「暂不归类」的文献有地方待）
    op.add_column("documents", sa.Column("project_id", sa.Uuid(), nullable=True))
    op.create_index("ix_documents_project_id", "documents", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_documents_project_id", table_name="documents")
    # SQLite 从 3.35 起支持 DROP COLUMN；本项目 SQLite 版本满足
    op.drop_column("documents", "project_id")

    op.drop_index("ix_research_projects_owner_id", table_name="research_projects")
    op.drop_index(
        "ix_research_projects_owner_archived", table_name="research_projects"
    )
    op.drop_index("uq_research_projects_owner_name", table_name="research_projects")
    op.drop_table("research_projects")
