"""多智能体协作子包（Sprint 10）：注册表 + 编排器 + 子 Agent 工具。"""

from app.services.agents.orchestrator import (
    AgentRunNotFound,
    get_run,
    list_runs,
    run_task,
    stats,
)
from app.services.agents.registry import AGENT_MAP, AGENTS, agent_catalog, resolve_agent
from app.services.agents.tools import AgentToolError

__all__ = [
    "AGENTS",
    "AGENT_MAP",
    "AgentRunNotFound",
    "AgentToolError",
    "agent_catalog",
    "get_run",
    "list_runs",
    "resolve_agent",
    "run_task",
    "stats",
]
