"""全局研究助理（P8，2026-12-16）的请求 / 响应模型。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class AssistantAskRequest(BaseModel):
    """一句话。"""

    task: str = Field(min_length=2, max_length=2000, description="自然语言一句话：要找什么 / 问什么")


class AssistantLink(BaseModel):
    """产出链接（前端 router.push(to)）。"""

    label: str
    to: str


class AssistantItem(BaseModel):
    """卡里的一条：命中 / 引用。"""

    title: str
    subtitle: str = ""
    snippet: str = ""


class AssistantOutcome(BaseModel):
    """「它做了什么」：一张卡。

    `kind`：search / qa / review（三条支持的）；failed（跑了但失败）；
    unsupported（分给了助理第一版不接的 Agent，没跑）。
    """

    kind: str
    headline: str
    text: str = ""
    #: 命中的**总数**（`items` 最多列 8 条 —— 两者要分开写，否则脚注会说「8 条」而实际 10 条）
    total: int = 0
    items: list[AssistantItem] = Field(default_factory=list)
    link: AssistantLink | None = None


class AssistantAnswer(BaseModel):
    """一次提问的完整结果。"""

    task: str
    #: 路由到的 Agent key / 显示名
    agent: str
    agent_name: str
    #: 为什么（规则命中 / 模型判定）
    reason: str
    #: 路由用的大模型（None = 规则路由）
    route_model: str | None = None
    #: 在不在第一版支持的三条里
    supported: bool
    #: 真跑了吗
    executed: bool
    run_id: str | None = None
    run_status: str | None = None
    run_error: str | None = None
    #: 运行给的汇总话（未配模型时是规则拼的，可能为空）
    run_answer: str | None = None
    outcome: AssistantOutcome
    #: 路由日志 id
    log_id: str
    created_at: datetime


class AssistantRouteItem(BaseModel):
    """路由日志里的一条。"""

    id: str
    task: str
    agent: str
    agent_name: str
    reason: str
    model: str | None = None
    supported: bool
    run_id: str | None = None
    created_at: datetime
