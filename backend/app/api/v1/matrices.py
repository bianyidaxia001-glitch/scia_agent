"""文献矩阵接口（P1，2026-12-16）。

前缀 `/matrices`。可见性：本人 + 管理员（同综述口径；矩阵是个人工作稿）。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/matrices` | 勾文献建一份；`?async=true` → 202 + job_id |
| GET | `/matrices` | 我的矩阵列表 |
| GET | `/matrices/{id}` | 详情（行 + 单元格 + 状态） |
| PATCH | `/matrices/{id}/cells` | 改一格（覆盖语义） |
| DELETE | `/matrices/{id}` | 删除 |
| GET | `/matrices/{id}/export` | 导出 Word（docx） |

同步模式（默认）与异步模式跑的是同一段代码（同 `/reviews`）：都先建 job，
都走 `job_runner` 的 `_run_matrix`。同步只是在同一进程里把它跑完。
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
from app.models.job import JobKind, JobStatus
from app.models.matrix import DocMatrix
from app.models.user import User
from app.schemas.job import JobAccepted
from app.schemas.matrix import MatrixCellUpdate, MatrixCreate, MatrixDetail, MatrixSummary
from app.services import job_runner
from app.services import jobs as jobs_service
from app.services import matrix as matrix_service
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/matrices", tags=["文献矩阵（P1）"])

#: job.error_code → HTTP 状态码（同对 /reviews 的口径）
_ERROR_STATUS: dict[str, int] = {
    "LLM_FAILED": 502,
    "MODEL_NOT_CONFIGURED": 422,
    "NO_DOCUMENTS": 400,
    "TOO_MANY_DOCUMENTS": 422,
}


def _get_matrix(db: Session, user: User, matrix_id: uuid.UUID) -> DocMatrix:
    """只看本人的矩阵。

    **管理员也不看别人的**：矩阵是个人工作稿（写着读到一半的摘要提取结果），
    不像综述有「可见范围」这种对外属性。不开放管理员查看 → 少一个越权面。
    """
    matrix = db.get(DocMatrix, matrix_id)
    if matrix is None or matrix.owner_id != user.id:
        raise ApiError(404, "MATRIX_NOT_FOUND", "矩阵不存在或您无权访问")
    return matrix


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="新建文献矩阵（勾文献 → 5 个内容列 + 3 个题录列）",
    response_model=None,
    responses={
        201: {"model": MatrixDetail, "description": "同步模式：直接返回矩阵详情"},
        202: {"model": JobAccepted, "description": "异步模式：返回任务 id，轮询 GET /jobs/{id}"},
    },
)
def create_matrix(
    payload: MatrixCreate,
    request: Request,
    background: BackgroundTasks,
    async_mode: bool = Query(default=False, alias="async", description="true = 202 + job_id，后台抽取"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """建一份矩阵并（同步或异步）抽取。

    两种模式与 `/reviews` 相同：`?async=false`（默认）同步等结果，`?async=true`
    立即 202，前端轮询 `/jobs/{id}`。同步模式也会留下 job 历史。
    """
    # 先建空壳（含题录行），用户刷新列表能立刻看到一条「生成中」
    matrix = matrix_service.create_matrix(
        db, owner=current_user, doc_ids=[str(item) for item in payload.doc_ids], title=payload.title
    )
    job = jobs_service.enqueue(
        db,
        owner=current_user,
        kind=JobKind.matrix.value,
        title=f"抽取文献矩阵：{matrix.title}"[:256],
        payload={"matrix_id": str(matrix.id)},
        progress_total=2,
    )
    if async_mode:
        background.add_task(job_runner.run_job, job.id)
        accepted = JobAccepted(
            job_id=job.id,
            kind=job.kind,
            title=job.title,
            message="矩阵正在后台抽取，可以关掉页面，回来再看结果",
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
            job.error_code or "MATRIX_FAILED",
            job.error or "矩阵抽取失败",
        )
    if job.status == JobStatus.cancelled.value:
        raise ApiError(409, "JOB_CANCELLED", "任务已取消")
    db.refresh(matrix)
    record_audit(
        db,
        action=AuditAction.matrix_generate,
        actor=current_user,
        target_type="doc_matrix",
        target_id=matrix.id,
        detail={"doc_count": matrix.doc_count},
        request=request,
    )
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(matrix_service.serialize(matrix)),
    )


@router.get("", response_model=list[MatrixSummary], summary="我的文献矩阵列表")
def list_matrices(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[MatrixSummary]:
    rows = db.scalars(
        select(DocMatrix)
        .where(DocMatrix.owner_id == current_user.id)
        .order_by(DocMatrix.created_at.desc())
    ).all()
    return [MatrixSummary(**matrix_service.summary_of(item)) for item in rows]


@router.get("/{matrix_id}", response_model=MatrixDetail, summary="矩阵详情")
def get_matrix(
    matrix_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MatrixDetail:
    matrix = _get_matrix(db, current_user, matrix_id)
    return MatrixDetail(**matrix_service.serialize(matrix))


@router.patch("/{matrix_id}/cells", response_model=MatrixDetail, summary="改一格（覆盖）")
def update_matrix_cell(
    matrix_id: uuid.UUID,
    payload: MatrixCellUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MatrixDetail:
    matrix = _get_matrix(db, current_user, matrix_id)
    matrix = matrix_service.update_cell(
        db,
        matrix,
        document_id=payload.document_id,
        dimension=payload.dimension,
        text=payload.text,
    )
    return MatrixDetail(**matrix_service.serialize(matrix))


@router.delete(
    "/{matrix_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除矩阵"
)
def delete_matrix(
    matrix_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    matrix = _get_matrix(db, current_user, matrix_id)
    target_id = matrix.id
    db.delete(matrix)
    db.commit()
    record_audit(
        db,
        action=AuditAction.matrix_delete,
        actor=current_user,
        target_type="doc_matrix",
        target_id=target_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{matrix_id}/export",
    summary="导出文献矩阵（Word .docx）",
    response_class=Response,
    responses={200: {"content": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document": {}}}},
)
def export_matrix(
    matrix_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    matrix = _get_matrix(db, current_user, matrix_id)
    if matrix.status != matrix_service.MATRIX_READY:
        raise ApiError(409, "MATRIX_NOT_READY", "矩阵还没生成完，稍后再导出")
    content = matrix_service.to_docx(matrix)
    record_audit(
        db,
        action=AuditAction.matrix_export,
        actor=current_user,
        target_type="doc_matrix",
        target_id=matrix.id,
        detail={"format": "docx"},
    )
    name = quote(f"{matrix.title}.docx")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename=matrix.docx; filename*=UTF-8''{name}"
        },
    )
