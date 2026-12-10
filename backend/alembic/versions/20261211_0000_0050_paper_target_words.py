"""论文的目标字数（B4）。

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-10

## 为什么存在论文表上而不是用户偏好里

目标字数是**每篇稿子**的属性：一篇会议短文 4000 字、一篇期刊长文 12000 字，
而同一个作者会同时写这两篇。存成用户偏好（`scia.pref.*`）的话，
所有稿子共用一个目标，第二篇开始进度条就是错的。

## 为什么允许 NULL

「没设目标」与「目标 0 字」在行为上完全不同：
- NULL → 不显示进度条（不催）
- 0 → 任何字数都超过目标，进度条恒满

大部分稿子不会设目标，所以默认 NULL 是唯一合理的起点。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("paper_drafts") as batch:
        batch.add_column(
            sa.Column(
                "target_words",
                sa.Integer(),
                nullable=True,
                comment="目标总字数（正文，不含参考文献）；NULL = 未设定",
            )
        )


def downgrade() -> None:
    # 降级丢掉的是「作者给自己定的目标」—— 无法从其它表恢复。
    # 与 0044–0049 同类：结构可逆、数据不可逆。详见 docs/迁移编号表.md §9。
    with op.batch_alter_table("paper_drafts") as batch:
        batch.drop_column("target_words")
