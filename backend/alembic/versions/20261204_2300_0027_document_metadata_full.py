"""文献元数据全字段（B3-8）。

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-04

## 为什么加这 7 列

GB/T 7714 的期刊条目是「作者. 题名[J]. 刊名, 年, 卷(期): 起-止页.」。
`documents` 此前有 authors(JSON) / keywords(JSON) / tags_text，但**没有 volume、
没有 issue、没有 pages** —— 于是导出的参考文献只能写「（格式缺失）」，
而 Crossref / BibTeX 里这些字段本来都有，是**抓到了没存**。

| 列 | 为什么是这个类型 |
|---|---|
| `volume` / `issue` / `pages` | **字符串**。中文期刊有「S1」「增刊」「3-4」，页码有「12-18」「e1234」「1-10+」，拆整数必丢 |
| `publisher` | 学位论文/专著的出版方，GB/T 7714 的 `[D]`/`[M]` 条目要用 |
| `authors_text` / `keywords_text` | `authors`/`keywords` 是 JSON 列，跨 SQLite/PG 的 `LIKE` 语义不一致。照 `tags_text` 的既有做法再存一份可检索拼接串，给 B3-10 正文/作者搜索与 B3-11 自动补全用 |
| `source` | 来源渠道（crossref/pubmed/arxiv/cnki/ris）。**与 `source_type` 不是一回事**：后者是录入方式枚举（doi/link/bibtex/manual），被 `agents/tools.py` 统计用 |
| `deleted_at` | 软删除。**不删行**：分块/摘录/引用池都指着它，硬删会一起带走 |

## 为什么 `deleted_at` 用可空时间而不是 `is_deleted` 布尔

时间能回答「什么时候删的」，而布尔不能 —— 用户问「我上周删的那篇」时，
没有时间就只能逐条猜。代价是多 8 字节，可忽略。

## 为什么 `source` 可空不回填

老数据（198 篇）的真实来源已不可考：按 `source_type` 推会得出「全部 pdf」这种
假结论（实际有一批是早期 DOI 导入后被改成 pdf 的）。**宁可 NULL 也不猜** ——
统计时把 NULL 归为「未知来源」，比给一个错的渠道名诚实。

## 索引

- `authors_text`：B3-11 自动补全的前缀匹配走它；
- `source`：按渠道统计；
- `deleted_at`：**每个 list 查询都会带 `IS NULL`**，不建索引等于每次都全表扫。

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
revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

#: (列名, 类型, 是否建索引)。顺序即添加顺序，便于与模型对照。
COLUMNS: list[tuple[str, sa.types.TypeEngine, bool]] = [
    ("volume", sa.String(length=32), False),
    ("issue", sa.String(length=32), False),
    ("pages", sa.String(length=64), False),
    ("publisher", sa.String(length=255), False),
    ("source", sa.String(length=32), True),
    ("authors_text", sa.String(length=2048), True),
    ("keywords_text", sa.String(length=1024), False),
    ("deleted_at", sa.DateTime(timezone=True), True),
]


def upgrade() -> None:
    for name, type_, need_index in COLUMNS:
        # 带 server_default 的两列（authors_text / keywords_text）：
        # 表里已有 198 行，NOT NULL 不给默认值会让 ALTER 直接失败。
        # 默认值用空串而不是 NULL，因为模型上是 `nullable=False, default=""`，
        # 两者口径要一致，否则 autogenerate 会长期报差异。
        if name in {"authors_text", "keywords_text"}:
            op.add_column(
                "documents",
                sa.Column(name, type_, nullable=False, server_default=""),
            )
        else:
            op.add_column("documents", sa.Column(name, type_, nullable=True))
        if need_index:
            op.create_index(f"ix_documents_{name}", "documents", [name])

    # 回填 authors_text / keywords_text：已有 198 行的 JSON 列里其实有数据，
    # 不回填的话 B3-10 的「按作者搜」对老文献全部失效，而用户看不出原因。
    # 用 Python 逐行做（而不是 SQL 字符串拼接）：JSON 解析与分隔符规则只写一处。
    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, authors, keywords FROM documents")
    ).fetchall()
    for row in rows:
        authors = _as_list(row[1])
        keywords = _as_list(row[2])
        conn.execute(
            sa.text(
                "UPDATE documents SET authors_text = :a, keywords_text = :k WHERE id = :id"
            ),
            {"a": join_text(authors), "k": join_text(keywords), "id": row[0]},
        )


def join_text(items: list[str]) -> str:
    """拼接成可检索串：`|张三|李四|`。

    **前后都补 `|`** 是为了让 `LIKE '%|张三|%'` 能精确匹配某个作者 ——
    不补的话「张三」会命中「张三丰」。
    """
    cleaned = [str(item).strip() for item in items if str(item).strip()]
    if not cleaned:
        return ""
    return "|" + "|".join(cleaned) + "|"


def _as_list(raw) -> list[str]:
    """JSON 列读出来可能是 list、字符串（老数据）、None —— 统一成 list。"""
    import json

    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(item) for item in raw]
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except ValueError:
            # 早期有一批是「张三, 李四」的裸字符串，按逗号拆
            return [item.strip() for item in text.split(",") if item.strip()]
        return [str(item) for item in parsed] if isinstance(parsed, list) else []
    return []


def downgrade() -> None:
    # 顺序与 upgrade 相反：先删索引再删列。
    # 反过来在 PostgreSQL 上会报「列被索引引用」；SQLite 不报，
    # 所以这个顺序错只会在生产炸（0024 已记过同一条）。
    for name, _type, need_index in reversed(COLUMNS):
        if need_index:
            op.drop_index(f"ix_documents_{name}", table_name="documents")
        op.drop_column("documents", name)
