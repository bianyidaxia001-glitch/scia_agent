"""答辩模拟接口（P2，2026-12-16）。

前缀 `/defense-sets`。可见性：**仅本人**（个人准备材料，同文献矩阵口径）。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/defense-sets` | 选一篇论文草稿或综述 → 生成 15 个答辩问题；`?async=true` → 202 + job_id |
| GET | `/defense-sets` | 我的题集列表 |
| GET | `/defense-sets/{id}` | 详情（15 条问题） |
| PATCH | `/defense-sets/{id}/questions/{index}` | 切换某条「加入待办」 |
| DELETE | `/defense-sets/{id}` | 删除 |
| GET | `/defense-sets/{id}/export` | 导出 Markdown（.md） |

同步（默认）与异步（`?async=true`）走同一段代码：都先建 job，都走
`job_runner._run_defense`。同步只是把 job 在同一会话里跑完（同 `/reviews`、`/matrices`）。
"""

import logging
import uuid
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction
from app.models.defense import DefenseSet
from app.models.job import JobKind, JobStatus
from app.models.user import User
from app.schemas.defense import DefenseCreate, DefenseDetail, DefenseQuestionUpdate, DefenseSummary
from app.schemas.job import JobAccepted
from app.services import defense as defense_service
from app.services import job_runner
from app.services import jobs as jobs_service
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/defense-sets", tags=["答辩模拟（P2）"])

#: job.error_code → HTTP 状态码（同 /reviews、/matrices 口径）
_ERROR_STATUS: dict[str, int] = {
    "LLM_FAILED": 502,
    "MODEL_NOT_CONFIGURED": 422,
    "NO_CONTENT": 422,
    "EMPTY_RESULT": 502,
}


def _get_set(db: Session, user: User, set_id: uuid.UUID) -> DefenseSet:
    """只看本人的题集（管理员也不看别人的 —— 个人准备材料）。"""
    defense_set = db.get(DefenseSet, set_id)
    if defense_set is None or defense_set.owner_id != user.id:
        raise ApiError(404, "DEFENSE_NOT_FOUND", "答辩模拟不存在或您无权访问")
    return defense_set


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="新建答辩模拟（按论文/综述内容推演 15 个答辩问题）",
    response_model=None,
    responses={
        201: {"model": DefenseDetail, "description": "同步模式：直接返回题集详情"},
        202: {"model": JobAccepted, "description": "异步模式：返回任务 id，轮询 GET /jobs/{id}"},
    },
)
def create_defense(
    payload: DefenseCreate,
    request: Request,
    background: BackgroundTasks,
    async_mode: bool = Query(default=False, alias="async", description="true = 202 + job_id，后台生成"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """建一份答辩模拟并（同步或异步）生成问题。

    空内容（所选稿件各章都是空的）→ 422 `NO_CONTENT`，不花一次模型调用。
    """
    defense_set = defense_service.create_defense_set(
        db,
        owner=current_user,
        source_type=payload.source_type,
        source_id=payload.source_id,
        concepts=payload.concepts,
    )
    job = jobs_service.enqueue(
        db,
        owner=current_user,
        kind=JobKind.defense.value,
        title=f"模拟答辩：{defense_set.source_title}"[:256],
        payload={"defense_id": str(defense_set.id)},
        progress_total=2,
    )
    if async_mode:
        background.add_task(job_runner.run_job, job.id)
        accepted = JobAccepted(
            job_id=job.id,
            kind=job.kind,
            title=job.title,
            message="答辩问题正在后台推演，可以关掉页面，回来再看结果",
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=jsonable_encoder(accepted),
        )

    job_runner.run_job(job.id, session=db)
    db.refresh(job)
    if job.status == JobStatus.failed.value:
        raise ApiError(
            _ERROR_STATUS.get(job.error_code or "", 500),
            job.error_code or "DEFENSE_FAILED",
            job.error or "答辩模拟生成失败",
        )
    if job.status == JobStatus.cancelled.value:
        raise ApiError(409, "JOB_CANCELLED", "任务已取消")
    db.refresh(defense_set)
    record_audit(
        db,
        action=AuditAction.defense_generate,
        actor=current_user,
        target_type="defense_set",
        target_id=defense_set.id,
        detail={"source_type": defense_set.source_type, "questions": len(defense_set.questions or [])},
        request=request,
    )
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(defense_service.serialize(defense_set)),
    )


@router.get("", response_model=list[DefenseSummary], summary="我的答辩模拟列表")
def list_defense_sets(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DefenseSummary]:
    rows = db.scalars(
        select(DefenseSet)
        .where(DefenseSet.owner_id == current_user.id)
        .order_by(DefenseSet.created_at.desc())
    ).all()
    return [DefenseSummary(**defense_service.summary_of(item)) for item in rows]


@router.get("/{set_id}", response_model=DefenseDetail, summary="答辩模拟详情")
def get_defense_set(
    set_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DefenseDetail:
    defense_set = _get_set(db, current_user, set_id)
    return DefenseDetail(**defense_service.serialize(defense_set))


@router.patch(
    "/{set_id}/questions/{index}",
    response_model=DefenseDetail,
    summary="切换某条问题「加入待办」",
)
def update_defense_question(
    set_id: uuid.UUID,
    index: int,
    payload: DefenseQuestionUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DefenseDetail:
    defense_set = _get_set(db, current_user, set_id)
    defense_set = defense_service.update_question(
        db, defense_set, index=index, todo=payload.todo
    )
    return DefenseDetail(**defense_service.serialize(defense_set))


@router.delete("/{set_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除答辩模拟")
def delete_defense_set(
    set_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    defense_set = _get_set(db, current_user, set_id)
    target_id = defense_set.id
    db.delete(defense_set)
    db.commit()
    record_audit(
        db,
        action=AuditAction.defense_delete,
        actor=current_user,
        target_type="defense_set",
        target_id=target_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{set_id}/export",
    summary="导出答辩模拟（Markdown）",
    response_class=Response,
    responses={200: {"content": {"text/markdown": {}}}},
)
def export_defense_set(
    set_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    defense_set = _get_set(db, current_user, set_id)
    if defense_set.status != defense_service.DEFENSE_READY:
        raise ApiError(409, "DEFENSE_NOT_READY", "还没生成完，稍后再导出")
    text = defense_service.to_markdown(defense_set)
    record_audit(
        db,
        action=AuditAction.defense_export,
        actor=current_user,
        target_type="defense_set",
        target_id=defense_set.id,
        detail={"format": "md"},
    )
    name = quote(f"{defense_set.title[:60]}.md")
    return Response(
        content=text.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=defense.md; filename*=UTF-8''{name}"
        },
    )
