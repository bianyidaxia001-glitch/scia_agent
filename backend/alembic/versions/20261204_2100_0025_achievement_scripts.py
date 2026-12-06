"""讲解稿版本表 `achievement_scripts`（B5-25）。

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-04

## 为什么加

改造前组会讲解稿**不落库**：`POST /achievements/script` 是纯函数，
前端把结果放在弹窗的 ref 里，关掉就没了。点「换一版」时上一版被覆盖，
用户没有任何退路 —— 中午调好的那一版下午就找不回来了。

B5-25 要求「生成 3 版能并存、能选、能删」。本迁移只做第一步：建表。
接口（同步 201 / 异步 202 + `GET /achievements/scripts`）在 `api/v1/achievements.py`。

## 为什么没有 status 列

综述有 `generating / completed / failed`，因为它**先建行再干活**：生成早期就要
把 id 交给 job（`on_created`），取消时靠它定位半成品。

讲解稿一次调用 10–30 秒、没有可分阶段，**干完才建行**。表里每一行都是完整稿子，
不存在「生成中」的行，也就不需要状态机。

## 为什么只有两条索引

- `(owner_id, created_at)`：主查询是「我的稿子按时间倒序」，两列联合走一条；
- `project_id`：切换课题要过滤，与 0024 给 `reviews` / `paper_drafts` 加的口径一致。

其余列（focus / model）不做索引：单表最多几十行，扫全表比回表更省。

## 为什么不建数据库级外键约束（project_id）

**沿用 0021 / 0024 的既有定论**：SQLite 给已有表加外键要重建整张表，
且默认不强制；删课题时由 `project_service.delete_project` 在应用层置空，
写在应用层才能被测试守住，换 PostgreSQL 行为也一致。

`owner_id` 保留外键（新表建约束零成本，且它是不可空的强关系）。

## 应用方式

```bash
cd backend
python -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "achievement_scripts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("focus", sa.String(length=200), nullable=False),
        sa.Column("only_include_in_ppt", sa.Boolean(), nullable=False),
        sa.Column("script", sa.Text(), nullable=False),
        sa.Column("opening", sa.Text(), nullable=False),
        sa.Column("highlights", sa.JSON(), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("estimated_minutes", sa.Float(), nullable=False),
        sa.Column("covered_count", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_achievement_scripts_owner_id", "achievement_scripts", ["owner_id"]
    )
    op.create_index(
        "ix_achievement_scripts_owner_created",
        "achievement_scripts",
        ["owner_id", "created_at"],
    )
    op.create_index(
        "ix_achievement_scripts_project_id", "achievement_scripts", ["project_id"]
    )


def downgrade() -> None:
    op.drop_index(
        "ix_achievement_scripts_project_id", table_name="achievement_scripts"
    )
    op.drop_index(
        "ix_achievement_scripts_owner_created", table_name="achievement_scripts"
    )
    op.drop_index("ix_achievement_scripts_owner_id", table_name="achievement_scripts")
    op.drop_table("achievement_scripts")
