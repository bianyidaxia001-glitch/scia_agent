"""导师留言附件（菜单 #13：导师与学生沟通传文件）。

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-15

## 为什么加

11.15 线上会议议题四：需求方要求导师与学生沟通**能传文件**。
现有 `mentor_feedback` 只有文字，学生交作业、导师发批注都只能靠微信外传，
等于把沟通截断在系统外。

## 设计：附件单独成表，不在留言表加字段

| 方案 | 问题 |
| --- | --- |
| 在 `mentor_feedback` 加 `attachment_key` 等字段 | **一条留言只能带一个文件**。学生交作业常常多个文件，导师发资料也一样 |
| 附件单独成表（本方案） | 一条留言 N 个附件，且能记录「谁传的」 |

`side` 列区分 `mentor` / `student`：同一条留言下导师和学生各自可以传，
列表里要能分开显示，不然分不清哪个是「导师给的资料」哪个是「学生交的作业」。

## 为什么不复用 `qa_attachments`

那个表的语义是「问答会话的附件」，绑 `conversation_id`。挂到留言上会把
两个互不相干的业务耦在一起：删会话会误删留言附件，权限模型也不一样
（问答附件只要会话主人可见，留言附件要收发双方可见）。

## 应用方式

```bash
cd backend
python -m alembic upgrade head
```
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mentor_feedback_attachments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "feedback_id",
            sa.Uuid(),
            sa.ForeignKey("mentor_feedback.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # 谁传的：mentor / student。用于列表分组与权限判断
        sa.Column("side", sa.String(16), nullable=False),
        sa.Column("uploader_id", sa.Uuid(), nullable=False),
        sa.Column("file_key", sa.String(512), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("file_sha256", sa.String(64), nullable=True),
        sa.Column("content_type", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_mentor_feedback_attachments_feedback",
        "mentor_feedback_attachments",
        ["feedback_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_mentor_feedback_attachments_feedback",
        table_name="mentor_feedback_attachments",
    )
    op.drop_table("mentor_feedback_attachments")
