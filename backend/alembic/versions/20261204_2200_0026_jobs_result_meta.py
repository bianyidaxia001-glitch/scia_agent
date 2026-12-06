"""`jobs.result_meta`：任务结果的结构化摘要（B2-7）。

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-04

## 为什么加

论文批量生成（`paper_batch`）的语义是「**单章失败不中断其余**」：
跑完 6 章里 5 成 1 败，是**正常完成**，不是失败。

那 1 章为什么失败，必须让用户看见（他得知道去补哪一章）。但现有两列都放不下：

- 塞 `error` → job 变 `failed`，前端就看不到那 5 章已完成，语义也错；
- 塞 `payload` → payload 是**入参快照**，重跑/排查时读它必须只能看到入参。
  混进产出后，「这次到底传了什么」就永远查不清了。

所以加一列 JSON：`{generated: 5, failed: [{section_kind, reason}]}`。
后续 kind 复用同一列（简报写条数、多智能体写各 agent 摘要），不再加列。

## 为什么可空、不回填

老任务（review / achievement_script）没有这个需求，留 NULL 即可。
回填成 `{}` 反而让「有没有值」失去意义 —— 前端要靠 NULL 判断
「这类任务不提供摘要」，而不是去猜空对象是什么意思。

## 应用方式

```bash
cd backend
python -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SQLite 原生支持加可空列，不重建表
    op.add_column("jobs", sa.Column("result_meta", sa.JSON(), nullable=True))


def downgrade() -> None:
    # SQLite 3.35+ 原生支持 DROP COLUMN（本项目演示库已满足，见迁移编号表 §4）
    op.drop_column("jobs", "result_meta")
