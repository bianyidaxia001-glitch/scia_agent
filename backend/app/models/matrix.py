"""文献矩阵模型（P1，2026-12-16）。

## 为什么是独立一张表，而不是挂在综述的 `content.extraction_table` 上

综述的抽取表（B4-1）是「生成综述」的副产物：要先生成一份完整综述（1–2 分钟、
要检索片段、要引用校验）才会得到那张表。但「写综述前先把 10 篇做成对照表」
这件事**不需要综述正文** —— 用户只想要那张表。

所以矩阵独立成表：只收 `doc_ids` → 抽一句话级的 5 个内容字段（研究对象 / 数据 /
方法 / 结论 / 不足）+ 3 个题录字段（作者 / 年份 / 期刊，直接来自 `documents`）。

## 为什么不复用 `review_extract` 的抽取表结构

那张表的单元格带 `keys`（[K1] 引用编号）—— 那依赖 RAG 的片段登记表
（`registry`），独立矩阵没有检索步骤，只有摘要。所以矩阵的单元格只有
`text` + `status`，不强行套用带编号的那套。

## `status` 的取值

| 值 | 含义 |
|---|---|
| `ok` | 模型从摘要里抽到了内容 |
| `not_reported` | 模型说「摘要没写这一项」→ 单元格显示「—」 |
| `no_source` | **这篇文献没有摘要**（56/337 篇）→ 整行不送模型，格子留空，不编 |
| `edited` | 人工改过（覆盖模型原文） |

`no_source` 与 `not_reported` 分开：前者是「我们没给它材料」，后者是
「它读了但没写」。混成一个，读表的人分不清「这篇没摘要」还是「这篇没提方法」。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow

#: 矩阵状态（一条记录的生命周期只有三步：生成中 → 就绪 / 失败）。
MATRIX_GENERATING = "generating"
MATRIX_READY = "ready"
MATRIX_FAILED = "failed"


class DocMatrix(Base):
    """一份「文献 × 维度」矩阵。"""

    __tablename__ = "doc_matrices"
    __table_args__ = (
        Index("ix_doc_matrices_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    doc_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: 5 个内容维度（列名，顺序即列序）。题录三列（作者 / 年份 / 期刊）不入此列。
    dimensions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: 行 = 文献。结构见 `services/matrix.py` 的 `build_row`。
    rows: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=MATRIX_GENERATING)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<DocMatrix {self.id} {self.title!r} {self.status}>"


def new_row(
    *,
    document_id: str,
    title: str,
    authors: list[str],
    year: int | None,
    venue: str | None,
    has_abstract: bool,
) -> dict[str, Any]:
    """一行的初始骨架（还没抽单元格）。"""
    return {
        "document_id": document_id,
        "title": title,
        "authors": list(authors or []),
        "year": year,
        "venue": venue,
        "has_abstract": has_abstract,
        "cells": {},
        "note": "",
    }
