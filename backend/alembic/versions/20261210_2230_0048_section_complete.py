"""章节「已定稿」标记（B3 大纲视图）。

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-10

## 为什么需要这一列

B3 大纲视图要显示每章状态：空 / 草稿 / 完成。

前两个**可以由内容推导**（字数为 0 就是空，有字数就是草稿），
但「完成」推导不出来 —— 一篇文章内容写满了却还在改，与
「写完了、不再动」在数据上完全一样。唯一的判据是作者自己说。

所以：空/草稿自动判，完成靠人标。不给人工标记的话，
「完成」这一列只能靠字数阈值猜，猜错时表现为「明明还在改却标完成」，
比没有这一列更误导。

## 为什么不复用 generation_meta

`generation_meta` 是**生成参数留痕**（model / prompt_hint / generated_at），
语义是「这段是怎么来的」。往里塞 `is_complete` 会把两种不相干的信息
混在一个 JSON 里，后续按 `generation_meta->>'is_complete'` 查询
既无法建索引、又要求所有读方都先判断键存在。

单独一列 `Boolean NOT NULL DEFAULT 0` 是最小的正确做法：
查询可索引、类型明确、旧数据自动为「未完成」。

## 为什么默认 0 而不是 NULL

`NULL` 在这里没有额外信息量 —— 「旧数据不知道完不完成」与
「旧数据未完成」在行为上完全一致（都要显示为草稿、都可被标记）。
用 `NULL` 会迫使前端多写一条 `=== null` 分支，而那条分支
永远不会产生不同的界面。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("paper_sections") as batch:
        batch.add_column(
            sa.Column(
                "is_complete",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )


def downgrade() -> None:
    # 降级丢掉「哪些章已定稿」—— 无法从其它表恢复。
    # 与 0044–0047 同类：结构可逆、数据不可逆。详见 docs/迁移编号表.md §9。
    with op.batch_alter_table("paper_sections") as batch:
        batch.drop_column("is_complete")
