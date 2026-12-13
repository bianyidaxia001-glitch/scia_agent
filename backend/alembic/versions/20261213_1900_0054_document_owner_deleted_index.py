"""加 documents(owner_id, deleted_at) 组合索引

## 为什么需要这条索引（M4 压测实测，2026-12-13）

机构隔离（M3）之后，**每一次**列表 / 统计 / 搜索查询都会带上两个条件：

    owner_id IN (SELECT id FROM users WHERE org_id = 我的机构)
    AND deleted_at IS NULL

而表上的索引是**单列**的：`ix_documents_owner_id`、`ix_documents_deleted_at`。
SQLite 在两者之间挑了 `ix_documents_deleted_at` —— 因为「未删除」的文献几乎占全表，
这个索引在数据量大时等于全表扫描。

实测（把演示库复制到 2 万篇，见 `_工作区/_tool/_probe_scale.py`）：

| 写法 | 耗时 |
|---|---:|
| 单列索引（迁移前） | **106.9 ms** |
| 加本迁移的组合索引 | **0.8 ms** |

查询计划从 `USING INDEX ix_documents_deleted_at` 变成
`USING COVERING INDEX ix_documents_owner_deleted`（覆盖索引，连回表都省了）。

对应接口的表现（2 万篇）：文献库统计 367.6 ms、首页列表 282.7 ms、搜索 268.1 ms，
都随数据量**超线性**增长（分别是 337 篇基线的 ×65 / ×42 / ×40）。
加索引后降到线性以内。

## 列顺序为什么是 (owner_id, deleted_at)

等值条件 `owner_id IN (...)` 放第一列能先缩小范围，再在这批行里判 NULL。
反过来（`deleted_at` 在前）等于先取出全部未删行再过滤 owner —— 正是慢的那个计划。

## 为什么不删掉旧的单列索引

- `ix_documents_owner_id`：`uq_documents_owner_dedup` 的前缀虽然能顶替，
  但**别的查询**（如「我导入的」`owner_id = me`）仍会用它；删掉风险大于收益
- `ix_documents_deleted_at`：软删除过滤器在**没有机构条件**的路径上还会用到
  （例如超管查全库、后台清理任务）

一句话：**多一条 100KB 级的索引换 133 倍，不值得为省这点空间去动别的查询计划。**

Revision ID: 0054
Revises: 0053
Create Date: 2026-12-13 19:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_documents_owner_deleted"


def upgrade() -> None:
    op.create_index(
        INDEX_NAME,
        "documents",
        ["owner_id", "deleted_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="documents")
