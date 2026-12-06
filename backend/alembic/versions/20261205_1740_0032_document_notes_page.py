"""文献笔记加页码 `document_notes.page`（B3-18）。

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-05

## 为什么需要新列，而不是复用 `paragraph_index`

`paragraph_index` 指向 `/translate/segments` 返回的**段落序号**，
定位体系是「文本被切成了几段」。PDF 原文模式里没有段落 —— 只有页，
用户在 PDF 上选中一句话时，唯一能拿到的位置是「第 7 页」。

两者不能互相顶替：

- 拿页码填进 `paragraph_index`：`WorkTrace` 会显示成「第 7 段」，
  点定位时跳到第 7 段正文 —— 而那段与用户划的那句毫无关系（**静默指错**）；
- 拿段号填进 `page`：同理，阅读器会跳到第 3 页去找一段其实在第 40 页的文字。

所以两列并存、互斥（由 `schemas/note.py` 的校验器挡），
「哪一列有值」就说明这条摘录用的是哪套定位。

## 为什么允许为空

已有数据全是「段落摘录」或「问答沉淀」，两类都不需要页号；
新写入的问答沉淀同样不需要。`NULL` 是常态，不是缺失。

## 应用方式

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe -m alembic upgrade head
```
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 可空、无 server_default：存量行保持 NULL（= 不是 PDF 摘录），不需要回填。
    # 这是「新增列」里最安全的一类 —— 不给 NOT NULL 就不必写 server_default，
    # 也就不会在几百行的表上触发一次全表重写。
    op.add_column("document_notes", sa.Column("page", sa.Integer(), nullable=True))


def downgrade() -> None:
    """SQLite 从 3.35 起支持 DROP COLUMN，但**不能删带索引/约束的列**。

    `page` 不带索引也不在约束里，所以这条在两种方言上都成立。
    老版本 SQLite（<3.35）会直接报错 —— 那种环境请手工重建表，
    与 `docs/迁移编号表.md` 里记录的处理方式一致。
    """
    with op.batch_alter_table("document_notes") as batch:
        batch.drop_column("page")
