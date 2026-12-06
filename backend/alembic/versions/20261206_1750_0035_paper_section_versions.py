"""章节版本历史（B4-8）。

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-06

## 表结构

```
paper_section_versions(
  id, section_id FK paper_sections.id, title, content Text,
  revision Int, reason, editor_id FK users.id, created_at
)
```

索引 `(section_id, created_at)` —— 只按「某章的版本历史」查，按时间倒序。

## 与 `paper_sections.revision` 的关系

`revision` 是乐观锁（只能增、只留当前值），这张表是历史（多条、可回看）。
表里的 `revision` 列只是「这一版对应当时服务端第几版」的对照标签，**不参与校验**。
混用会立刻坏：回滚要求「内容往回退、版本号往前走」，而乐观锁要求它单调可信。

## 为什么 `ondelete="CASCADE"`

删草稿 / 删章节时版本必须跟着走 —— 否则会留下指向不存在章节的快照，
列表接口一查就 500（外键指向空）。SQLite 默认不强制外键，但
`review_versions` 的先例是显式写 CASCADE，这里保持同一口径。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "paper_section_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("section_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=False),
        sa.Column("editor_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["section_id"], ["paper_sections.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["editor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_paper_section_versions_section_created",
        "paper_section_versions",
        ["section_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_paper_section_versions_section_created",
        table_name="paper_section_versions",
    )
    op.drop_table("paper_section_versions")
