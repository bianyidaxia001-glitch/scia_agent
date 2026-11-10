"""示例笔记表（G08 样板页）。

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-10

## 迁移文件怎么写

- 文件名格式固定：`日期_时间_序号_说明.py`，`revision` 与 `down_revision` 首尾相接；
- `upgrade()` 建表，`downgrade()` 必须能**完整还原**（删表的顺序与建表相反）；
- 模型里声明的索引要在这里**逐个写出来**。只改 model 不写迁移，
  本地库不会变，部署到别的机器上就会因为缺列直接报错。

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

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "demo_samples",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        # CASCADE：删用户时把他的笔记一并删掉，否则外键约束会让删除失败
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_demo_samples_owner_id", "demo_samples", ["owner_id"])
    op.create_index("ix_demo_samples_created_at", "demo_samples", ["created_at"])
    op.create_index(
        "ix_demo_samples_owner_created", "demo_samples", ["owner_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_demo_samples_owner_created", table_name="demo_samples")
    op.drop_index("ix_demo_samples_created_at", table_name="demo_samples")
    op.drop_index("ix_demo_samples_owner_id", table_name="demo_samples")
    op.drop_table("demo_samples")
