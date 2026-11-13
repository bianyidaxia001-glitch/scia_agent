"""导师工作台（菜单 #13）：users 加 mentor_id 自关联列 + mentor 角色。

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-13

## 设计说明

- **角色不加列**：`users.role` 是 String(16)，直接加 `mentor` 枚举值即可，
  数据库层面零改动（这正是当初选字符串存角色的原因，见 models/user.py 注释）。
- **mentor_id 不用 ForeignKey 约束**：与项目其他表一致——SQLite 默认
  `PRAGMA foreign_keys=OFF`，约束不生效反而给人「有保护」的错觉；
  完整性由「指定导师」接口校验（导师必须存在且已通过审核）。
- **加索引**：导师工作台的核心查询是 `WHERE mentor_id = ?`，没有索引就是全表扫。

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

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("mentor_id", sa.Uuid(), nullable=True))
    op.create_index("ix_users_mentor_id", "users", ["mentor_id"])


def downgrade() -> None:
    op.drop_index("ix_users_mentor_id", table_name="users")
    op.drop_column("users", "mentor_id")
