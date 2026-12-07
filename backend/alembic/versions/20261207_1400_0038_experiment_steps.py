"""实验记录加执行步骤 `steps` 列（B5-19）。

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-07

## 为什么加

`experiment_plans`（0010）存的是**从文献里抽出来的方案**——「别人怎么做的」，
只读；`experiment_records` 存的是「我自己做的」。两者之间原本没有任何连接：
方案里的「扫描速度 800—1300 mm/s」要变成「我今天要按这个装调」，只能靠人记住。

`steps` 就是那条连接：把方案一键转成可勾的动作清单，勾一次留一个完成时间。
这是 B5-23 追溯链（文献方案 → 步骤 → 勾选 → 录指标 → 对比 → 出图 → PPT）的第一环，
也是整条链上唯一「只能靠人确认」的一环 —— 实验做没做、什么时候做的，系统猜不出来。

## 为什么是 JSON 列而不是新表

一条记录的步骤总数在个位数（方案通常给 4–6 个参数），且**永远整份读写**：
不会出现「按步骤查记录」「跨记录统计某一步」。建表要三处 join 才能凑出一条记录，
换来的只是「步骤可被单独索引」——而没有任何查询需要它。

同理不做「步骤模板表」：模板就是 `experiment_plans`，转出来的步骤是**一次性快照**，
方案后续变更不该回写已做过的实验（那样会让历史记录说谎）。

## 为什么 `id` 在 JSON 里

勾选要能对上「哪一步」。按下标匹配在增删步骤后会错位：删掉第 2 步之后，
原来第 3 步的下标变成 2，它拿到的 `done_at` 会是第 2 步的完成时间 ——
界面上看不出任何异常，只是一个时间被记到了另一件事上。

## 为什么 `done_at` 只由服务端写

前端时钟不可信（改系统时间、时区错配都会写进历史）。
服务端只做一件事：`done` 从 false 变 true 时打当前时间，从 true 变 false 时清空。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # NOT NULL + server_default：存量 5 条记录要能直接读出空列表，
    # 否则 ORM 拿到 NULL 会在 `for step in record.steps` 上抛 TypeError。
    # 表只有个位数行，全表重写的代价可以忽略。
    op.add_column(
        "experiment_records",
        sa.Column("steps", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )


def downgrade() -> None:
    op.drop_column("experiment_records", "steps")
