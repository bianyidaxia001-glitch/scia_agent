"""论文版式模板（B4-9）。

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-06

## 加了什么

`paper_drafts.template_key`（`String(32)`，NOT NULL，`server_default='journal_cn'`）。

## 为什么服务端默认值不可省

加这一列之前建的草稿没有这个字段。若只给 Python 侧 `default`，
迁移后老行的值是 NULL，而列是 NOT NULL —— SQLite 在 `ALTER TABLE ADD COLUMN`
时若不给默认值会直接失败；给了默认值才能让老数据自动落到「中文期刊」那套。

**这条也是「加 NOT NULL 列必须同时给 server_default」的一般规则**：
否则部署时会看到 `Cannot add a NOT NULL column with default value NULL`。

## 为什么不存整份模板参数

参数是代码里的常量（`services/paper_template.py` 里三个 dataclass）。
存快照会让「以后调整模板参数，老草稿不跟着变」—— 而那些参数是学术排版
惯例，应当全站一致，不是用户偏好。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "paper_drafts",
        sa.Column(
            "template_key",
            sa.String(length=32),
            nullable=False,
            server_default="journal_cn",
        ),
    )


def downgrade() -> None:
    op.drop_column("paper_drafts", "template_key")
