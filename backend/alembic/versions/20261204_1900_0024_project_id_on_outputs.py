"""5 张业务表加 `project_id`（B2-9）。

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-04

## 为什么加

`research_projects`（研究方向）此前只挂在 `documents` 上：**文献能分方向，
综述/论文/实验/成果/投稿不能**。用户的真实体感——

> 切到「激光增材制造」方向，文献库只剩 91 篇，
> 但综述列表还是全部 9 篇、论文还是全部 3 篇，
> 看不出「这些产出属于哪个课题」。

B2-9~12 就是把「课题」这一层从文献扩到全部产出。本迁移只做第一步：
加列、可空、老数据全 NULL。

## 为什么只加列、不加数据库级外键约束

**沿用 0021 的既有定论**（`documents.project_id` 就是这么加的），理由完全一样：

- SQLite 给已有表加外键必须 `batch_alter_table`（重建整张表并复制数据），
  风险大、收益小 —— SQLite 默认 `PRAGMA foreign_keys=OFF`，加了也不强制。
- 「删方向 → 产出退回未分类」的置空逻辑写在 `project_service.delete_project`，
  应用层显式执行，**能被测试守住**，换 PostgreSQL 行为也一致。

模型层仍保留 `ForeignKey("research_projects.id", ondelete="SET NULL")` 声明：
ORM 关系需要它，PostgreSQL 环境也能拿到约束检查。

> 这条口径对 5 张表同样成立。不要「顺手补上外键」—— 那会让 SQLite 每张表
> 都走一次全表重建，而收益是 0（约束不会被强制）。

## 为什么可空、不给默认值

- 老数据（9 综述 / 3 论文 / 5 实验 / 9 成果 / 2 投稿）**都不属于任何课题**。
  填默认课题等于凭空断言归属，用户会看到「未命名课题」里塞满东西。
- NULL 的语义正好是「未分类」，B2-12 会把它做成一个**明确可见**的入口，
  所以老数据不会「看起来丢了」。
- 建列时带 NOT NULL DEFAULT 在 SQLite 上虽可原地加，但语义是错的（见上）。

## 为什么不改路由 / 不加 URL 前缀

方案表 N3 曾提议「URL 带 `/p/{project_id}/` 前缀」，**已明确否决**：
30 条路由全要改，深链接、书签、审计日志里的 path 全部失效，
而收益只是「分享链接自带上下文」—— 一个查询参数就够。
课题维度一律走**查询参数**，不改路径。

## 索引

只给 `reviews` 与 `paper_drafts` 加：这两个列表会按「我的 + 某课题 + 时间倒序」查，
是最常走的路径。其余三张表个位数到几十行，单列扫描够快，加索引只是写放大。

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
revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

#: (表名, 是否建索引)。索引条件见模块 docstring 末段。
TABLES = [
    ("reviews", True),
    ("paper_drafts", True),
    ("experiment_records", False),
    ("achievements", False),
    ("submission_records", False),
]


def upgrade() -> None:
    for table, need_index in TABLES:
        # 纯加列、无默认值 → SQLite 原生支持，不重建表
        op.add_column(table, sa.Column("project_id", sa.Uuid(), nullable=True))
        if need_index:
            op.create_index(f"ix_{table}_project_id", table, ["project_id"])


def downgrade() -> None:
    # 顺序与 upgrade 相反：先删索引再删列。
    # 反过来在 PostgreSQL 上会报「列被索引引用」；SQLite 不报，
    # 所以这个顺序错只在生产炸 —— 必须按对的写。
    for table, need_index in reversed(TABLES):
        if need_index:
            op.drop_index(f"ix_{table}_project_id", table_name=table)
        op.drop_column(table, "project_id")
