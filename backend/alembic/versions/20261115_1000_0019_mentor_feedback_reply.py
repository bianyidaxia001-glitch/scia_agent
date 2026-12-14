"""导师留言加学生回复字段（菜单 #13：导师与学生交互）。

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-15

## 为什么加

需求方 11.13 原话：「之前还要做交互，**导师和学生之间还要做这个沟通**」。
0018 只做了「导师写 → 学生标已办」，是单向通知。学生有疑问没法问回去，
所以补一条回复字段。

## 设计说明

- **两列而不是新表**：一条留言对应一条回应，学生要追问就新起一轮留言。
  不建消息表，避免把「留言」做成「聊天」，那会连带出线程、分页、已读回执的复杂度。
- **两列同时写同时清**：`replied_at` 与 `student_reply` 成对，不留
  「有时间没内容」的孤儿状态。
- **都允许 NULL**：既有 7 条留言没有回复，迁移不能给默认值
  （给空字符串会让前端分不清「没回复」和「回复了空内容」）。

## 应用方式

```bash
cd backend
python -m alembic upgrade head
```
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # batch_alter_table：SQLite 不支持 ALTER TABLE ADD COLUMN 之外的多数变更，
    # 但要保证回滚可用，统一走 batch 模式（重建表）。
    with op.batch_alter_table("mentor_feedback") as batch:
        batch.add_column(sa.Column("student_reply", sa.Text(), nullable=True))
        batch.add_column(sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("mentor_feedback") as batch:
        batch.drop_column("replied_at")
        batch.drop_column("student_reply")
