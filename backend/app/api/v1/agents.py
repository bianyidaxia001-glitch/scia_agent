"""多智能体协作接口（Sprint 10）。

- 主控 Agent 路由 → 专职 Agent 执行 → 全过程落库（agent_runs）并写审计；
- 支持链式协作（chain）：多 Agent 按序执行，前序结果作为后续上下文；
- 失败不隐藏：run.status=failed 且 error 明确指出是第几步、哪个 Agent、什么原因。

异步（B2-7）：`POST /agents/run?async=true` → 202 + job_id。多轮 Agent 调用
（链式时每步一次大模型）最坏 5 分钟以上，同步等会假失败。进度按「第几步」报。
"""

import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.agent import AgentRun
from app.models.job import JobKind, JobStatus
from app.models.user import User
from app.schemas.job import JobAccepted
from app.schemas.agent import (
    AgentInfo,
    AgentRunBrief,
    AgentRunOut,
    AgentStats,
    RoutePreview,
    RoutePreviewRequest,
    RunAgentRequest,
)
from app.services import job_runner
from app.services import jobs as jobs_service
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


#: job.error_code → HTTP 状态码（同步模式要翻回改造前的状态码）
_AGENT_ERROR_STATUS: dict[str, int] = {
    "UNKNOWN_AGENT": 400,
    "MODEL_NOT_CONFIGURED": 422,
}


@router.post(
    "/run",
    status_code=status.HTTP_201_CREATED,
    summary="下发多智能体任务",
    response_model=None,
    responses={
        201: {"model": AgentRunOut, "description": "同步模式：直接返回运行详情"},
        202: {"model": JobAccepted, "description": "异步模式：轮询 GET /jobs/{id}"},
    },
)
def run_agents(
    payload: RunAgentRequest,
    background: BackgroundTasks,
    async_mode: bool = Query(
        default=False,
        alias="async",
        description="true = 立即返回 202 + job_id，后台执行；false = 同步等待（旧行为）",
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """下发任务：主控 Agent 路由（或显式指定 / 链式协作）后执行并落库。

    ## 两种模式（B2-7，2026-12-04）

    | `?async=` | 返回 | 何时用 |
    |---|---|---|
    | `false`（默认）| `201` + `AgentRunOut` | 脚本 / 测试 |
    | `true` | `202` + `JobAccepted` | 前端。链式协作每步一次大模型，最坏 5 分钟以上 |

    异步时失败原因在 job 里；**取消也会留一条 run**（status=failed，
    error 写明「第 N 步未开始」），过程记录不因取消而消失。
    """
    # Agent 名校验放在建任务之前：未知 Agent 当场 400，不要让用户
    # 在浮窗里等一轮才发现拼写错了
    for key in [*(payload.chain or []), *([payload.agent] if payload.agent else [])]:
        if key not in registry.AGENT_MAP:
            raise ApiError(
                400,
                "UNKNOWN_AGENT",
                f"未知 Agent：{key}；可用：{', '.join(registry.AGENT_MAP)}",
            )

    job = jobs_service.enqueue(
        db,
        owner=current_user,
        kind=JobKind.agent_chain.value,
        title=f"多智能体协作：{payload.task}"[:256],
        payload={
            "task": payload.task,
            "agent": payload.agent,
            "params": payload.params,
            "chain": payload.chain or None,
        },
    )

    if async_mode:
        background.add_task(job_runner.run_job, job.id)
        accepted = JobAccepted(
            job_id=job.id,
            kind=job.kind,
            title=job.title,
            message="多智能体正在后台协作，可以关掉页面，回来再看轨迹",
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=jsonable_encoder(accepted),
        )

    job_runner.run_job(job.id, session=db)
    db.refresh(job)
    if job.status == JobStatus.failed.value:
        raise ApiError(
            _AGENT_ERROR_STATUS.get(job.error_code or "", 500),
            job.error_code or "AGENT_FAILED",
            job.error or "多智能体任务失败",
        )
    if job.status == JobStatus.cancelled.value:
        raise ApiError(409, "JOB_CANCELLED", "任务已取消")
    if not job.result_ref:
        raise ApiError(500, "NO_RESULT", "任务成功但没有结果，属于实现缺陷，请反馈")
    run = db.get(AgentRun, uuid.UUID(job.result_ref))
    if run is None:
        raise ApiError(500, "NO_RESULT", "任务结果已不存在")
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(AgentRunOut.model_validate(run)),
    )


@router.get("/runs", response_model=list[AgentRunBrief], summary="我的运行历史")
def list_runs(
    limit: int = Query(30, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AgentRunBrief]:
    """当前用户的运行历史（管理员可见全部）。

    `steps_count` 是给前端历史列表区分「单 Agent / 协作链」用的；
    2026-12-21（P3-9）起由 `orchestrator.list_runs` 在库里用
    `json_array_length(steps)` 算好一起返回，不再把 steps 大 JSON 读到内存里数。
    """
    runs = orchestrator.list_runs(db, actor=current_user, limit=limit)
    out: list[AgentRunBrief] = []
    for run, steps_count in runs:
        brief = AgentRunBrief.model_validate(run)
        brief.steps_count = steps_count
        out.append(brief)
    return out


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
