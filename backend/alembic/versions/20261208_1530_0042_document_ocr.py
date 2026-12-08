"""文献加 `needs_ocr` / `ocr_status` 两列（B3-29）。

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-08

## 为什么加

扫描版 PDF（无文字层）在这之前**传不进来**：`extract_pdf_metadata` 抽不到文本
→ `metadata.is_insufficient` → 422 `METADATA_INSUFFICIENT`，并删掉刚落的文件。
用户手里就是一篇扫描的学位论文/老论文，软件说「改用含文本层的原文」——
他做不到。

B3-29 把它拆成两步：
1. **上传时接受**（用文件名当标题），标 `needs_ocr=true`；
2. 用户点「OCR 识别」时再逐页识别，成功后 `needs_ocr=false` 并写回分块。

## 为什么是两列而不是一列

`needs_ocr` 回答「这篇现在需不需要识别」（布尔，驱动界面上的按钮）；
`ocr_status` 回答「上一次识别到哪一步」（`pending` / `running` / `done` / `failed`）。

合成一列会有歧义：识别失败之后 `needs_ocr` 还是 true，但界面上要显示
「识别失败，可重试」而不是「识别」（前者带错误信息，后者像从没跑过）。

## 为什么 `ocr_status` 用字符串不用枚举

与 `jobs.status` / `attachments.kind` 同一取舍：SQLite 无枚举、PG 加值受限。
更重要的是这几个状态**会增**（将来要加 `partial`：识别了 30 页里 20 页），
加值不该需要一次迁移。

## 默认值

`needs_ocr` 默认 `false`：已有 199 篇文献都是有文字层的（`file_key` 非空的那 11 篇
都能抽出文本），不需要识别。新上传的扫描版才置 `true`。

`ocr_status` 默认 `NULL` 而不是 `'pending'`：没跑过就是没跑过，
用 `pending` 会让「从没上传过原文的文献」也显示成「等待识别」。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # `server_default` 必须给：`documents` 已有 199 行，
    # 加 NOT NULL 列而不给默认值会在已有行上失败。
    op.add_column(
        "documents",
        sa.Column(
            "needs_ocr",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "documents",
        sa.Column("ocr_status", sa.String(length=16), nullable=True),
    )

    # 部分索引（SQLite 3.8+ / PG 都支持 `WHERE`）：
    # 「有哪些文献等着识别」是个会在首页/列表里反复查的问题，
    # 而绝大多数行的 `needs_ocr` 是 false —— 全表索引的收益几乎为零。
    op.create_index(
        "ix_documents_needs_ocr",
        "documents",
        ["needs_ocr"],
        sqlite_where=sa.text("needs_ocr = 1"),
        postgresql_where=sa.text("needs_ocr = true"),
    )


def downgrade() -> None:
    op.drop_index("ix_documents_needs_ocr", table_name="documents")
    op.drop_column("documents", "ocr_status")
    op.drop_column("documents", "needs_ocr")
