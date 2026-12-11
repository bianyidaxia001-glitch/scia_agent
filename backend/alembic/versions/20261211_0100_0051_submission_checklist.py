"""投稿前检查清单（E2）。

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-11

## 为什么是 JSON 列而不是一张 `submission_checklist_items` 表

清单是**固定的 6 项**（格式 / 图表 / 参考文献 / 投稿信 / 伦理声明 / 数据可用性），
不是用户自定义的待办事项。6 条 × 每条投稿 = 一次投稿才 6 行，却要多一次 JOIN、
多一套增删改接口、多一组「条目被删了但记录还在」的空洞状态。

与 `status_history` 同一取舍（见 `models/submission.py` 的模块说明）：
条数少、总是整条读写、不需要按单条查询。

## 为什么默认 `{}` 而不是预填 6 个 false

存量记录加列时，`{}` 与 `{"format": false, ...}` 语义相同（缺 key = 未勾选），
但后者要求在迁移里枚举 6 个 key —— 一旦以后加第 7 项，迁移就得再写一遍。
**「缺 key 即未勾选」是唯一不需要迁移跟随的表示法**，
新增检查项时只改后端常量，老记录自动显示为未勾选。

## 为什么不存 `checked_at`

勾选时间对用户没有行为差异：没人会去查「格式这项是哪天勾的」。
真需要审计的话，`submission_records.updated_at` 已经跟着变了。
存了就要维护，维护就有不写入的路径 —— 不加。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("submission_records") as batch:
        batch.add_column(
            sa.Column(
                "checklist",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'"),
                comment='投稿前检查：{"format": true, ...}；缺 key = 未勾选',
            )
        )


def downgrade() -> None:
    # 降级丢掉的是「用户勾到第几项」—— 无法从其它表恢复。
    # 与 0044–0050 同类：结构可逆、数据不可逆。详见 docs/迁移编号表.md §9。
    with op.batch_alter_table("submission_records") as batch:
        batch.drop_column("checklist")
