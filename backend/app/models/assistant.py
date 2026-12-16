"""全局研究助理的路由日志（P8，2026-12-16）。

## 为什么单独一张表，不复用 `agent_runs`

`agent_runs` 记的是「跑过什么」（只有 3 条路由真跑）—— 但助理每次都会**先路由**：
一句话被分给哪个 Agent、为什么（规则命中 / 模型判定）、这个 Agent 在不在助理支持的三条里。
「分给了不支持的 Agent」这种**没有执行**的路由也要留痕 —— 否则「用户问了什么、系统怎么理解的」
就丢了，而这正是调路由提示词时唯一能看的数据。

所以：一次提问 = 一条 `assistant_routes`；真跑了才有 `run_id`（指向 `agent_runs`）。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class AssistantRoute(Base):
    """一次「一句话 → 路由到哪个 Agent」的记录。"""

    __tablename__ = "assistant_routes"
    __table_args__ = (
        # 主查询：某个人的路由日志，按时间倒序
        Index("ix_assistant_routes_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: 用户原话（超长截断到 2000 —— 与任务请求的上限一致）
    task: Mapped[str] = mapped_column(Text, nullable=False)
    #: 路由到的 Agent key（`registry.AGENT_MAP` 的键）
    agent: Mapped[str] = mapped_column(String(32), nullable=False)
    agent_name: Mapped[str] = mapped_column(String(64), nullable=False)
    #: 为什么（规则命中几处 / 模型给的理由）
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    #: 路由用的大模型（None = 规则路由）
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: 这条 Agent 在不在助理第一版支持的三条里
    supported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: 真跑了才有（`agent_runs.id`）
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
