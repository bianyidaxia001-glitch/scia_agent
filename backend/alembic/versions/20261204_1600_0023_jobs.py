"""异步任务表 `jobs`（B2-5）。

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-04

## 为什么加

综述、论文批量、研究方案、简报、讲解稿、多智能体六个生成功能此前都是
**同步 HTTP 请求**。后果有三个，都真实发生过：

1. **刷新即丢**：等 5 分钟，手滑刷新，结果没了（旧实现里 `reviews` 行先建出来
   但 `content` 永远是 NULL，用户看到一条「生成中」永远不动）。
2. **假失败**：超时由前端 / 代理决定（组会讲解稿 120s，而后端最坏 360s），
   后端其实成功了，用户看到的是失败。
3. **无法取消**：关掉页面，后端那条大模型调用还在跑，token 照样烧。

`jobs` 把「发起」与「执行」拆开：POST 立刻 202 + job_id，前端轮询。

## 为什么 `status` 是 String 不是 PG enum

PG 的 `ALTER TYPE ... ADD VALUE` 在事务内有限制，SQLite 完全不支持枚举。
用字符串 + 应用层校验（`services/jobs.py` 是唯一写入口），两边都能跑。
代价是数据库拦不住非法值 —— 可接受，因为 status 只由 `transition()` 改。

## 为什么 `cancel_requested` 单独一列

它是**请求**不是结果。任务正在调用大模型（同步、不可中断）时，点取消不能
立刻写 `status='cancelled'` —— 那个调用还在跑，跑完会把结果写进去，
于是出现「已取消但结果存在」。正确流程是置标记，任务在**阶段之间的检查点**
自己看到标记再退出。两个字段分开存才能表达这个中间态。

## 为什么 `result_ref` 是字符串

6 种任务的结果落在 6 张不同的表。建 6 个可空外键会让表变宽且每加一种任务
就要一次迁移。存主键字符串，前端按 `kind` 去对应接口取详情。
代价是删结果行不会级联清 job —— 但 job 是历史记录，本就应该留着。

## 为什么 `payload` 用 JSON

重启后要能重跑，也要能排查「当时到底传了什么」。不同 kind 的参数完全不同
（综述是 topic/doc_ids，论文批量是 section_ids），单独建列会得到一张稀疏宽表。

## 索引怎么定

最常做的两个查询：
- 「我的某类任务，按时间倒序」→ `ix_jobs_owner_kind_created`（三列联合）
- 调度器扫「还在跑的任务」→ `ix_jobs_status`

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
revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("stage", sa.String(length=64), nullable=True),
        sa.Column("progress_current", sa.Integer(), nullable=False),
        sa.Column("progress_total", sa.Integer(), nullable=False),
        sa.Column("result_ref", sa.String(length=64), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["project_id"], ["research_projects.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_jobs_owner_id", "jobs", ["owner_id"])
    op.create_index("ix_jobs_status", "jobs", ["status"])
    op.create_index(
        "ix_jobs_owner_kind_created", "jobs", ["owner_id", "kind", "created_at"]
    )


def downgrade() -> None:
    # 索引随表一起删（SQLite 与 PG 都如此），显式 drop 只为对齐 autogenerate 输出
    op.drop_index("ix_jobs_owner_kind_created", table_name="jobs")
    op.drop_index("ix_jobs_status", table_name="jobs")
    op.drop_index("ix_jobs_owner_id", table_name="jobs")
    op.drop_table("jobs")
