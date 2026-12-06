"""检索框自动补全的索引 `documents.title` 前缀索引（B3-11）。

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-05

## 这一支只做一件事：让「标题前缀」走索引

`/library/suggest` 先按 `title LIKE '关键词%'` 取候选，再拿子串补齐。
前缀那一段是唯一能用索引的形态 —— 子串（`%x%`）在任何数据库上都是全表扫，
这一点没有索引可救，所以它只作为**补足**（见 `services/library.suggest_documents`）。

## 为什么按方言写两种索引

| 库 | 索引 | 为什么 |
|---|---|---|
| SQLite | `(title COLLATE NOCASE)` | SQLite 只对「列 + NOCASE 索引」启用 LIKE 前缀优化。实测 `EXPLAIN QUERY PLAN`：建了它，`title LIKE 'x%'` 从 `SCAN documents` 变成 `SEARCH documents USING INDEX`；换成 `lower(title)` 表达式索引则仍是 `SCAN`（LIKE 优化不认表达式） |
| PostgreSQL | `(title text_pattern_ops)` | PG 的默认 collation 下 btree 不保证支持 LIKE 前缀；`text_pattern_ops` 是让它可用的标准做法。上线后要更快的子串检索走 `pg_trgm`（方案表 D4） |

**注意两侧的大小写语义不同**：SQLite 的 `LIKE` 对 ASCII 默认不区分大小写，
PG 区分。所以 PG 上搜 `laser` 不会在前缀段命中 `Laser powder…`，
会落到子串段（`ilike`）被补上 —— 结果正确，只是排在后面。这个差异是方言自带的，
不在应用层用 `lower()` 抹平：`lower(title) LIKE …` 会让 SQLite 用不上 NOCASE 索引
（实测仍是 SCAN），等于把索引白建。

## 为什么不在 `models/document.py` 里声明

模型里的 `Index` 会进 `Base.metadata.create_all`，而建表发生在**测试**里，
测试库是 SQLite、生产是 PG —— 同一份 DDL 只能对一种方言合法。
索引只影响性能、不影响正确性，所以放在迁移里、按方言建，
测试库没有它也不会让用例失败（补全用例不测执行计划）。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

SQLITE_INDEX = "ix_documents_title_nocase"
PG_INDEX = "ix_documents_title_pattern"


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        # `IF NOT EXISTS` 在这里不是防御性写法：SQLite 的 DDL 不能回滚，
        # 上一次 upgrade 中途失败（比如被 kill）会留下这个索引，
        # 重跑时不加这个子句就永远卡在「index already exists」。
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {SQLITE_INDEX} "
            "ON documents (title COLLATE NOCASE)"
        )
    elif dialect == "postgresql":
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {PG_INDEX} ON documents (title text_pattern_ops)"
        )
    # 其它方言（测试里可能见到）不建：索引是性能优化，缺了不影响正确性。


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        op.execute(f"DROP INDEX IF EXISTS {SQLITE_INDEX}")
    elif dialect == "postgresql":
        op.execute(f"DROP INDEX IF EXISTS {PG_INDEX}")
