"""导师留言表（菜单 #13 第二阶段：导师与学生交互）。

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-14

## 设计说明

- **不加外键约束**：与项目其他表一致——SQLite 默认 `PRAGMA foreign_keys=OFF`，
  约束不生效反而给人「有保护」的错觉；完整性由接口层校验
  （收件人必须是当前导师名下的学生）。
- **三个索引**：学生收件箱（student_id + created_at）、导师侧历史
  （mentor_id + created_at）、未读/未办统计（student_id + status）。
- **状态两档 + 两个时间戳**：`status` 只表达「办没办」，`read_at` 单独表达
  「看没看」。合成一个字段就分不清「看了没做」和「还没看」。

## 改了 model 之后一定要做的事

```bash
cd backend
python -m alembic heads          # 确认只有一个 head
python -m alembic upgrade head   # 应用到当前库
```
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mentor_feedback",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("mentor_id", sa.Uuid(), nullable=False),
        sa.Column("student_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_mentor_feedback_mentor_id", "mentor_feedback", ["mentor_id"])
    op.create_index("ix_mentor_feedback_student_id", "mentor_feedback", ["student_id"])
    op.create_index(
        "ix_mentor_feedback_student_created", "mentor_feedback", ["student_id", "created_at"]
    )
    op.create_index(
        "ix_mentor_feedback_mentor_created", "mentor_feedback", ["mentor_id", "created_at"]
    )
    op.create_index(
        "ix_mentor_feedback_student_status", "mentor_feedback", ["student_id", "status"]
    )


def downgrade() -> None:
    op.drop_index("ix_mentor_feedback_student_status", table_name="mentor_feedback")
    op.drop_index("ix_mentor_feedback_mentor_created", table_name="mentor_feedback")
    op.drop_index("ix_mentor_feedback_student_created", table_name="mentor_feedback")
    op.drop_index("ix_mentor_feedback_student_id", table_name="mentor_feedback")
    op.drop_index("ix_mentor_feedback_mentor_id", table_name="mentor_feedback")
    op.drop_table("mentor_feedback")
