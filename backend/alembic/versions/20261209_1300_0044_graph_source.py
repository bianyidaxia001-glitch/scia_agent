"""图谱来源标注 + LLM 抽取结果缓存（B9-6）。

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-09

## 三处改动

| 表 | 改动 | 用途 |
|---|---|---|
| `graph_entities` | 加 `source` | `lexicon` / `llm` / `merged` / `manual` |
| `graph_relations` | 加 `source` | 同上 |
| `domain_extractions` | **新表** | 缓存 LLM 抽取结果，实现「不重抽」 |

## 为什么需要「不重抽」，以及为什么必须是缓存而不是标记

**问题**：LLM 抽取在关系层面**不可复现**。2026-12-09 实测同一段医学摘要连跑 3 次，
实体三次完全一致（7 个），但关系是 **4 / 4 / 7** 条。`temperature=0` 压不住
（DeepSeek 这类 MoE 模型在温度 0 下仍有专家路由与批处理顺序的非确定性）。

**为什么必须缓存，不能只打标记**：

`build_graph` 是**整体重建** —— 一进来就删除所有未锁定的实体与关系。
如果只标记「这篇抽过了」然后跳过去调 LLM，那重建时这篇文献就没有任何节点了，
图上直接消失。

所以「不重抽」的完整含义是：**重新建图时用上次存下的抽取结果，不再调模型**。
这就必须把抽取结果（实体 + 关系 + 依据句）持久化。

## 为什么单独一张表而不是 `documents` 加 JSON 列

- `documents` 已有 36 列，再塞一个可能几 KB 的 JSON 会让每次查文献都拖上它；
- 抽取结果按 (文献, 本体) 维度，一个文献可能被两套本体抽过（多学科文献），
  一个 JSON 列装不下两个维度；
- 缓存要能被单独清理（换模型后清空重跑），独立表一句 `DELETE` 就够。

## 唯一约束为什么是 `(document_id, ontology_id)` 而不是加 `version`

「同一文献 + 同一本体」只保留**最新一份**缓存。旧版本没有保留价值 ——
版本一变就该重抽，旧结果再也用不上。加 `version` 进唯一键会让表无限增长。

版本存在行里（`version` 列），建图时比对：相同就用缓存，不同就重抽并覆盖。
这样「换了提示词」会自动失效，「没换」就永久复用。

## 为什么 `entities` / `relations` 存 JSON 而不是拆成两张表

它们是**一次抽取的原子结果**：要么一起用、要么一起丢，从不单独查询。
拆表要维护外键、要处理「一半写入成功」的一致性问题，收益只有「能 SQL 查单个实体」——
而那个需求由 `graph_entities` 承担，缓存表只服务「重放」。

## `downgrade` 必须能跑

`0042` / `0043` 都有完整 downgrade，`test_migrations_roundtrip` 会逐级上下。
漏写会让整条链断在这里。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---- graph_entities.source
    with op.batch_alter_table("graph_entities") as batch:
        batch.add_column(
            sa.Column("source", sa.String(length=16), nullable=False, server_default="lexicon")
        )
    op.create_index("ix_graph_entities_source", "graph_entities", ["source"])

    # ---- graph_relations.source
    with op.batch_alter_table("graph_relations") as batch:
        batch.add_column(
            sa.Column("source", sa.String(length=16), nullable=False, server_default="lexicon")
        )
    op.create_index("ix_graph_relations_source", "graph_relations", ["source"])

    # ---- domain_extractions（新表）
    op.create_table(
        "domain_extractions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        #: 本体 id（`generic` / `additive` / `corporate_finance` …）
        sa.Column("ontology_id", sa.String(length=32), nullable=False),
        #: 抽取时的本体版本。与当前版本不同则重抽。
        sa.Column("version", sa.String(length=32), nullable=False),
        #: `[{name, type, quote}]`
        sa.Column("entities", sa.JSON(), nullable=False),
        #: `[{subject, predicate, object, quote, confidence}]`
        sa.Column("relations", sa.JSON(), nullable=False),
        #: 被丢弃条目的统计（按原因）。排查「为什么这篇抽得少」用。
        sa.Column("dropped", sa.JSON(), nullable=True),
        sa.Column("entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("relation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    # 唯一：同一文献 + 同一本体只留最新一份（见 docstring）
    op.create_index(
        "uq_domain_extractions_doc_ontology",
        "domain_extractions",
        ["document_id", "ontology_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_domain_extractions_doc_ontology", table_name="domain_extractions")
    op.drop_table("domain_extractions")

    op.drop_index("ix_graph_relations_source", table_name="graph_relations")
    with op.batch_alter_table("graph_relations") as batch:
        batch.drop_column("source")

    op.drop_index("ix_graph_entities_source", table_name="graph_entities")
    with op.batch_alter_table("graph_entities") as batch:
        batch.drop_column("source")
