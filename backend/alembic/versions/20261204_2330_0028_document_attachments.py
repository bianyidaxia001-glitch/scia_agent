"""文献附件表 `document_attachments`（B3-5）。

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-04

## 为什么加

`documents` 上只有一组扁平文件列（`file_key` / `file_name` / `file_size`），
**一篇文献只能有一个文件**，也没有地方记「这是什么东西」。真实场景里一篇会挂
原文 PDF、补充材料、数据集、录用函 —— 一个列装不下。

## 迁移时**必须**把已有 `file_key` 落成 `kind=fulltext` 行

漏迁的直接后果是「原文打不开」：新代码列附件清单时看到 0 条，
而阅读器仍读 `file_key`（兼容期以它为准），于是**列表说没有原文、点开却能看**
这种自相矛盾。演示库有 11 篇带原文的文献，全部要迁。

## 为什么 `documents.file_key` 不删

D7 的兼容决定。`file_key` 被阅读器、PDF 导图、分块、去重扫描等 6 处直接读；
改成「只读附件表」要同时改 6 处，任何一处漏改只表现为某个功能 404，
定位成本远高于收益。双写期内**以 `file_key` 为准**（`library.fulltext_file_key`），
附件表是可列出的清单。等 B3-13 阅读器重做时再翻转。

## 为什么 `kind` 是字符串

SQLite 不支持枚举，PG 加值受限；更重要的是**允许扩展** ——
用户想挂「代码」「图片」不该因为枚举里没有就得改迁移。

## 索引

- `(document_id, created_at)`：主查询「某篇的全部附件，按时间正序」；
- `(document_id, kind)`：「这篇有没有原文」的前置判断（全文检索 / 阅读器）。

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
revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_attachments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("file_key", sa.String(length=512), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("size", sa.Integer(), nullable=True),
        sa.Column("content_type", sa.String(length=128), nullable=True),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.ForeignKeyConstraint(["uploaded_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_document_attachments_doc",
        "document_attachments",
        ["document_id", "created_at"],
    )
    op.create_index(
        "ix_document_attachments_doc_kind",
        "document_attachments",
        ["document_id", "kind"],
    )

    # 回填：已有原文全部落成 kind=fulltext 行。**漏迁 = 列表说没原文**
    #
    # ## 幂等（B3-28，2026-12-08）
    #
    # 原来这里是**无条件** INSERT。Alembic 的 version 表保证了「同一个库只跑一次
    # upgrade」，正常流程不会重复 —— 但有两种真实场景会：
    #
    #   ① `alembic stamp` 之后重跑（手工修库、环境重建时都会用到 stamp）；
    #   ② 把这段 SQL 抄进运维脚本单独执行（看起来"只是补数据"，
    #      重跑一次就多一倍的 fulltext 行）。
    #
    # 重复行的后果不是报错，而是**界面上一篇文献挂两份原文**；
    # 更难受的是「删除附件」只删掉一条、另一条还在 → 用户以为删除失败。
    #
    # 判据用 `NOT EXISTS` 而不是「先 SELECT 再在 Python 里判断」：
    # 一次 SQL 搞定，也避免「查完到插入之间被插了」的窗口
    # （迁移里没有并发，但写法一致更省心）。
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT d.id, d.file_key, d.file_name, d.file_size, d.owner_id "
            "FROM documents d "
            "WHERE d.file_key IS NOT NULL AND d.file_key != '' "
            "  AND NOT EXISTS ("
            "    SELECT 1 FROM document_attachments a "
            "    WHERE a.document_id = d.id AND a.kind = 'fulltext'"
            "  )"
        )
    ).fetchall()
    for row in rows:
        conn.execute(
            sa.text(
                "INSERT INTO document_attachments "
                "(id, document_id, kind, file_key, filename, size, content_type, uploaded_by, created_at) "
                "VALUES (:id, :doc, 'fulltext', :key, :name, :size, NULL, :by, :at)"
            ),
            {
                # 迁移里必须自己造 UUID（模型层的 default 不生效，
                # 这是绕过 ORM 直接写 SQL 的代价）
                "id": _uuid_hex(),
                "doc": row[0],
                "key": row[1],
                "name": row[2] or "原文.pdf",
                "size": row[3],
                "by": row[4],
                "at": _now(),
            },
        )


def _uuid_hex() -> str:
    """SQLite 存 Uuid 是 32 位无连字符 hex；PG 需要带连字符。

    迁移要两边都能跑，所以按方言给格式。
    """
    import uuid

    value = uuid.uuid4()
    dialect = op.get_bind().dialect.name
    return str(value) if dialect == "postgresql" else value.hex


def _now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(sep=" ")


def downgrade() -> None:
    # 表随索引一起删；显式 drop 只为对齐 autogenerate 输出
    op.drop_index(
        "ix_document_attachments_doc_kind", table_name="document_attachments"
    )
    op.drop_index("ix_document_attachments_doc", table_name="document_attachments")
    op.drop_table("document_attachments")
