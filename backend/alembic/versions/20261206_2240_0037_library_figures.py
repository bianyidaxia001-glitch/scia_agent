"""图库表 `library_figures`（B5-30）。

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-06

## 为什么加

绘图页产出的图只存在两处：用户下载到本地，或留在浏览器 localStorage 草稿里。
想用同一张图做 PPT（B5-27）和成果页，得重导一次再手动找文件；换台电脑就没了。
**图是研究过程的产物，不是临时文件**，要有服务端的一份。

## 为什么不做自动 GC

计划表明确要求「只增不删 + 手动管理」。引用计数没做对会**删掉在用的图**：
一张图可能同时被 PPT 某一页、成果页「主要图表」、实验记录回传引用。
一旦按「引用数为 0 就删」清理（PPT 平时引用数是 0，只在导出时读），
用户三个月后打开旧 PPT 重导就发现图没了 —— 而那时原图早已想不起来。

代价是会攒废图，但那比「悄悄删掉还要用的图」好得多。
**删除只能是用户手点**。

## 为什么图不存 BLOB

300dpi 双栏图 300KB–1.5MB。存 BLOB 会让列表页每次 `SELECT *` 都把图读进内存，
演示库也会从 13MB 涨到几十 MB，且每次改动产生新 blob（见 `.gitignore` 关于
SQLite 二进制的注释）。放 `storage/` 则列表只读元数据，取图走单独接口。

## 为什么 `width/height/dpi` 由前端上报而不是后端解码

解码一张 1.5MB PNG 只为读尺寸要几百毫秒。前端 `canvas` 本来就知道自己的
像素数与设定的 dpi，顺手带上即可。后端只用它做合理性提示（如 dpi 为 0），不阻断 ——
**拦下来会让「上传老图」这种合理用法直接失败**。

## 索引

- `(owner_id, created_at)`：主查询「我的图，按时间倒序」；
- `project_id`：「这个课题有哪些图」（B2-11 的课题维度）。

## 应用方式

```bash
cd backend
python -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "library_figures",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column(
            "source", sa.String(length=16), nullable=False, server_default="chart"
        ),
        sa.Column("chart_kind", sa.String(length=24), nullable=True),
        sa.Column("file_key", sa.String(length=512), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("size", sa.Integer(), nullable=True),
        sa.Column("content_type", sa.String(length=128), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("dpi", sa.Integer(), nullable=True),
        sa.Column("width_mm", sa.Integer(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("research_projects.id"),
            nullable=True,
        ),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_library_figures_owner_created",
        "library_figures",
        ["owner_id", "created_at"],
    )
    op.create_index(
        "ix_library_figures_project", "library_figures", ["project_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_library_figures_project", table_name="library_figures")
    op.drop_index("ix_library_figures_owner_created", table_name="library_figures")
    op.drop_table("library_figures")
