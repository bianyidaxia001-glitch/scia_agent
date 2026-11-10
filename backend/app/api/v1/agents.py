"""多智能体协作接口（Sprint 10）。

- 主控 Agent 路由 → 专职 Agent 执行 → 全过程落库（agent_runs）并写审计；
- 支持链式协作（chain）：多 Agent 按序执行，前序结果作为后续上下文；
- 失败不隐藏：run.status=failed 且 error 明确指出是第几步、哪个 Agent、什么原因。
"""

import logging
import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.user import User
from app.schemas.agent import (
    AgentInfo,
    AgentRunBrief,
    AgentRunOut,
    AgentStats,
    RoutePreview,
    RoutePreviewRequest,
    RunAgentRequest,
)
from app.services.agents import orchestrator, registry

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agents", tags=["多智能体协作"])


@router.get("/catalog", response_model=list[AgentInfo], summary="子 Agent 目录")
def list_agents(current_user: User = Depends(get_current_user)) -> list[dict]:
    """返回可用的专职 Agent 列表（含职责与触发关键词，便于用户理解路由）。"""
    return registry.agent_catalog()


@router.post("/route", response_model=RoutePreview, summary="路由预览（不执行）")
def preview_route(
    payload: RoutePreviewRequest,
    current_user: User = Depends(get_current_user),
) -> dict:
    """只做路由判定，不执行任何 Agent，便于用户确认识别是否正确。"""
    key, reason, model_name = registry.route_task(payload.task, actor=current_user)
    spec = registry.AGENT_MAP[key]
    return {"agent": key, "name": spec.name, "reason": reason, "model": model_name}


@router.post(
    "/run",
    response_model=AgentRunOut,
    status_code=status.HTTP_201_CREATED,
    summary="下发多智能体任务",
)
def run_agents(
    payload: RunAgentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    """下发任务：主控 Agent 路由（或显式指定 / 链式协作）后执行并落库。"""
    for key in [*(payload.chain or []), *( [payload.agent] if payload.agent else [] )]:
        if key not in registry.AGENT_MAP:
            raise ApiError(
                400,
                "UNKNOWN_AGENT",
                f"未知 Agent：{key}；可用：{', '.join(registry.AGENT_MAP)}",
            )

    run = orchestrator.run_task(
        db,
        actor=current_user,
        task=payload.task,
        agent=payload.agent,
        params=payload.params,
        chain=payload.chain or None,
    )
    return run


@router.get("/runs", response_model=list[AgentRunBrief], summary="我的运行历史")
def list_runs(
    limit: int = Query(30, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    """当前用户的运行历史（管理员可见全部）。"""
    return orchestrator.list_runs(db, actor=current_user, limit=limit)


@router.get("/stats", response_model=AgentStats, summary="运行统计")
def run_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """成功/失败数、平均耗时与各 Agent 调用分布。"""
    return orchestrator.stats(db, actor=current_user)


@router.get("/runs/{run_id}", response_model=AgentRunOut, summary="运行详情")
def get_run(
    run_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    """查看一次运行的完整轨迹与结果（越权访问按不存在处理）。"""
    try:
        return orchestrator.get_run(db, actor=current_user, run_id=run_id)
    except orchestrator.AgentRunNotFound as exc:
        raise ApiError(404, "RUN_NOT_FOUND", str(exc)) from None
