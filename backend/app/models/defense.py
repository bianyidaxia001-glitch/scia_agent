"""答辩模拟（P2，2026-12-16）。

## 它是什么

选一篇论文草稿或一份综述 → 一条 prompt 推演 **最多 15 个答辩时可能被问的问题**，
每条带「为什么会被问」「答案要点（3 条）」「风险等级」，可标「加入待办」、可导出 Markdown。

## 为什么单独一张表，而不是挂在 `paper_drafts` 上

一篇论文可能被模拟多次（不同重点概念、改稿之后再来一次）。加一列 JSON 只能存一套；
独立表 = 多次生成各留一份，可删可对比。

## 为什么 `source_id` 不设外键

源（论文 / 综述）删掉之后，答辩题集仍应能看（它是用户准备过的材料）；
设 FK + CASCADE 会在删源时把答辩题集悄悄删掉。只存 id + 标题快照（`source_title`）。

## 「加入待办」= `todo: true`

系统没有全局待办表 —— 首页的「待办」是从数据推导的。这里「待办」就是这一条
**被用户标成『答辩前要重点准备』**，存在 `questions` 数组里（每项一个 bool）。
不建第二张表：15 条以内的小数组，判「有没有待办」是前端过滤一下的事。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow

#: 源类型
SOURCE_PAPER = "paper"
SOURCE_REVIEW = "review"

#: 风险等级（唯一词汇表；前端与导出都认这三个）
RISK_HIGH = "high"
RISK_MEDIUM = "medium"
RISK_LOW = "low"

#: 题集状态
DEFENSE_GENERATING = "generating"
DEFENSE_READY = "ready"
DEFENSE_FAILED = "failed"


class DefenseSet(Base):
    """一份答辩模拟题集。"""

    __tablename__ = "defense_sets"
    __table_args__ = (
        Index("ix_defense_sets_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    #: `paper` 或 `review`
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)
    #: 源主键（不设 FK，见模块 docstring）
    source_id: Mapped[str] = mapped_column(String(36), nullable=False)
    #: 源标题快照（源删了仍能显示「这是给哪篇做的」）
    source_title: Mapped[str] = mapped_column(String(500), nullable=False)
    #: 显示标题（默认「答辩模拟：<source_title>」）
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    #: 用户补充的关键概念（0–5 个）
    concepts: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: `[{question, why_asked, answer_points[], risk_level, todo}]`
    questions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=DEFENSE_READY)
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
        return f"<DefenseSet {self.id} {self.title!r} n={len(self.questions or [])}>"


def new_question(
    *,
    question: str,
    why_asked: str,
    answer_points: list[str],
    risk_level: str,
) -> dict[str, Any]:
    """一条问题的标准结构（新建时 `todo=False`）。"""
    return {
        "question": question,
        "why_asked": why_asked,
        "answer_points": list(answer_points),
        "risk_level": risk_level,
        "todo": False,
    }
