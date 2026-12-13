"""异步任务接口（B2-6）。

三个端点，只用得到这三个：

| 端点 | 用途 |
|---|---|
| `GET /jobs/{id}` | 轮询单条状态。前端每 1.5s 一次 |
| `GET /jobs?kind=` | 任务历史（「上次那篇综述跑到哪了」）|
| `POST /jobs/{id}/cancel` | 请求取消。**幂等**：重复调不报错 |

## 为什么没有 POST /jobs

任务的创建**不在这里** —— 它是各业务接口的副作用（`POST /reviews?async=1` 内部
建 job）。单独一个「建任务」端点会让前端可以造出没有 payload 语义的空任务，
而 handler 只认具体业务的 payload。每个 kind 只有一个合法入口，这是设计。

## 为什么 cancel 返回 200 而不是 204

前端要拿到「现在到底是不是已取消」。queued 的会立刻变成 cancelled，
running 的只是置了标记（还显示 running + cancel_requested=true）。
204 无 body 就分不出这两种，前端只能再 GET 一次。直接返回快照更省一次往返。
"""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.user import User
from app.schemas.job import JobPage, JobPublic
from app.services import jobs as jobs_service

router = APIRouter(prefix="/jobs", tags=["异步任务"])


def _to_public(job, db=None) -> JobPublic:
    """DB 行 → 对外结构。`db` 用于算「同类任务通常要多久」。

    只在**运行中**算估计：终态的任务已经知道实际耗时了，再给一个"通常"毫无意义，
    而每条轮询都多查一次历史是白花钱（轮询 2 秒一次，一个 50 秒的任务查 25 次）。
    """
    data = JobPublic.model_validate(job)
    data.elapsed_seconds = jobs_service.elapsed_seconds(job)
    if db is not None and not data.is_terminal:
        data.typical_seconds = jobs_service.typical_seconds(db, job.kind)
    return data


@router.get("/{job_id}", response_model=JobPublic, summary="任务状态")
def get_job(
    job_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobPublic:
    """轮询单条任务。只返回本人的 —— 别人的 job 一律 404。"""
    job = jobs_service.get_job(db, job_id, owner=current_user)
    if job is None:
        raise ApiError(404, "JOB_NOT_FOUND", "任务不存在")
    return _to_public(job, db)


@router.get("", response_model=JobPage, summary="任务列表")
def list_jobs(
    kind: str | None = Query(default=None, max_length=32, description="按任务类型过滤"),
    status_filter: str | None = Query(default=None, alias="status", max_length=20),
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobPage:
    """我的任务，按创建时间倒序。"""
    items = jobs_service.list_jobs(
        db, owner=current_user, kind=kind, status=status_filter, limit=limit
    )
    # 列表**不传 db**：`typical_seconds` 要查历史中位数，20 条就是 20 次查询，
    # 而列表只是「最近任务」的概览，不需要估计值。浮窗轮询单条时才需要。
    return JobPage(items=[_to_public(job) for job in items], total=len(items))


@router.post("/{job_id}/cancel", response_model=JobPublic, summary="取消任务")
def cancel_job(
    job_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobPublic:
    """请求取消。已是终态的任务原样返回（不报错，也不覆盖结果）。"""
    job = jobs_service.get_job(db, job_id, owner=current_user)
    if job is None:
        raise ApiError(404, "JOB_NOT_FOUND", "任务不存在")
    jobs_service.request_cancel(db, job)
    return _to_public(job, db)
