"""多智能体运行记录（Sprint 10）。

设计要点：
- 每次任务下发产生一条 run，完整记录路由决策、执行轨迹与结果（JSON），可追溯；
- status 只有 succeeded / failed，失败原因落 error 字段，绝不静默吞掉；
- result 存子 Agent 的结构化输出，answer 存主控 Agent 的自然语言总结。
"""

import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import JSON, DateTime, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class AgentRunStatus(str, Enum):
    """运行状态。"""

    succeeded = "succeeded"
    failed = "failed"


class AgentRun(Base):
    """一次多智能体任务的完整执行记录。"""

    __tablename__ = "agent_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)

    task: Mapped[str] = mapped_column(Text, nullable=False)
    # 显式指定则记录；智能路由时记录路由结果
    agent: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    route_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    steps: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<AgentRun {self.agent} {self.status}>"
