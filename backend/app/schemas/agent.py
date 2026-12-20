"""多智能体协作的请求 / 响应模型（Sprint 10）。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AgentInfo(BaseModel):
    """子 Agent 目录条目。"""

    key: str
    name: str
    description: str
    keywords: list[str] = Field(default_factory=list)
    admin_only: bool = False


class RunAgentRequest(BaseModel):
    """下发一次多智能体任务。"""

    task: str = Field(min_length=2, max_length=2000, description="自然语言任务描述")
    agent: str | None = Field(
        default=None, max_length=32, description="显式指定子 Agent；留空则由主控 Agent 路由"
    )
    chain: list[str] = Field(
        default_factory=list,
        max_length=5,
        description="链式协作：按顺序执行的子 Agent 列表（非空时忽略 agent）",
    )
    params: dict[str, Any] = Field(
        default_factory=dict, description="子 Agent 参数（如 doc_ids / group_id / doi / material）"
    )


class RoutePreviewRequest(BaseModel):
    """仅预览路由结果，不执行。"""

    task: str = Field(min_length=2, max_length=2000)


class RoutePreview(BaseModel):
    """路由预览结果。"""

    agent: str
    name: str
    reason: str
    model: str | None = None


class AgentRunOut(BaseModel):
    """运行记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task: str
    agent: str
    route_reason: str | None = None
    status: str
    steps: list[dict[str, Any]] = Field(default_factory=list)
    result: dict[str, Any] | None = None
    answer: str | None = None
    error: str | None = None
    model: str | None = None
    duration_ms: int
    created_at: datetime


class AgentRunBrief(BaseModel):
    """运行记录摘要（列表用，不含大体积 result）。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task: str
    agent: str
    status: str
    duration_ms: int
    error: str | None = None
    created_at: datetime
    # 步骤数（I3-3，2026-12-20）。列表里 `agent` 存的是第一步的 key（链式协作也一样），
    # 所以只凭它分不清「单 Agent」和「两三条链」—— 前端历史列表要靠这个数标「协作链 · N 步」。
    # 由路由层按 len(run.steps) 填（ORM 对象上没有这个属性）。
    steps_count: int = 0


class AgentStats(BaseModel):
    """运行统计。"""

    total: int
    succeeded: int
    failed: int
    success_rate: float | None = None
    avg_duration_ms: int
    by_agent: dict[str, int] = Field(default_factory=dict)
    llm_configured: bool
