"""图样式模板（D2）。

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-11

## 为什么新建表而不是加列

样式模板是**一组命名对象**（用户能存 1–12 套、能改名、能删），
不是某个已有实体的属性。加列的话「多套」就没有地方放。

## 为什么不给 `style` 加 CHECK 约束

`style` 是 JSON，SQLite 的 `json_valid()` 只验证「是不是合法 JSON」，
验证不了「titleSize 在 12–28 之间」。而这两个库里**能校验的只有合法性**，
范围校验一律在 Pydantic（`schemas/figure_template.py`）。

写一个「看起来更严」的 CHECK 会给人错觉：约束被加过了。
实际它拦不住 `{"title_size": 999}` —— 那比没有约束更危险。

## 迁移期是否有数据要搬

**没有**。前端原来的自定义样式存在 localStorage（`scia.figure.customStyles`），
数据库里从来没有过这张表。搬迁由前端在首次打开时做一次
（见 `frontend/src/utils/figureStyle.ts` 的 `migrateLocalStyles`）：
前端是唯一读得到那段 localStorage 的地方，SQL 搬不了。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "figure_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column(
            "style",
            sa.JSON(),
            nullable=False,
            comment="12 个样式字段（snake_case），范围校验在 schemas/figure_template.py",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        # 同一用户不能有两个同名模板（重名「保存」走覆盖，不走插入）
        sa.UniqueConstraint(
            "owner_id", "name", name="uq_figure_templates_owner_name"
        ),
    )
    op.create_index(
        "ix_figure_templates_owner_updated",
        "figure_templates",
        ["owner_id", "updated_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_figure_templates_owner_updated", table_name="figure_templates")
    op.drop_table("figure_templates")
    # 降级丢掉的是用户攒的样式 —— 无法从别处恢复。
    # 但前端有兜底：读不到接口时退回 localStorage（见 figureStyle.ts），
    # 所以降级不会让绘图页打不开，只是「换浏览器会丢」这个老问题回来。
    # 详见 docs/迁移编号表.md §9。
