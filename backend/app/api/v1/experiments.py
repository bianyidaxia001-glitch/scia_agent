"""实验记录接口（菜单 #6 左栏）。"""

from __future__ import annotations

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.errors import ApiError
from app.models.user import User
from app.schemas.experiment import (
    ExperimentAdviceResponse,
    ExperimentCompareRequest,
    ExperimentCompareResponse,
    ExperimentCreate,
    ExperimentListResponse,
    ExperimentRead,
    ExperimentUpdate,
)
from app.services import project_scope
from app.services import experiment as service
from app.services import experiment_advice, experiment_compare, experiment_figure
from app.services.llm_json import LLMJsonError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/experiment-records", tags=["experiment-records"])

@router.get("", response_model=ExperimentListResponse, summary="我的实验记录列表")
def list_experiments(
    status: str | None = Query(default=None, description="按状态筛选"),
    project_id: UUID | None = Query(
        default=None, description="只看该课题的实验；不传 = 全部"
    ),
    uncategorized: bool = Query(default=False, description="只看未分类（未归任何课题）"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentListResponse:
    """分页列出当前用户的实验记录，按创建时间倒序。可按课题过滤。"""
    pid, only_unc = project_scope.resolve_project_scope(
        project_id=project_id, uncategorized=uncategorized
    )
    items, total = service.list_records(
        db,
        user=user,
        status=status,
        page=page,
        page_size=page_size,
        project_id=pid,
        uncategorized=only_unc,
    )
    return ExperimentListResponse(
        items=[ExperimentRead.model_validate(i) for i in items], total=total
    )


@router.post("", response_model=ExperimentRead, summary="新增实验记录")
def create_experiment(
    payload: ExperimentCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentRead:
    """新增一条实验记录，metrics_key 不传时由后端生成。"""
    record = service.create_record(db, user=user, payload=payload)
    return ExperimentRead.model_validate(record)


@router.get("/{record_id}", response_model=ExperimentRead, summary="实验记录详情")
def get_experiment(
    record_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentRead:
    """取单条实验记录。admin 可看全部（与列表口径一致）。"""
    record = service.get_visible_record(db, user=user, record_id=record_id)
    return ExperimentRead.model_validate(record)


@router.patch("/{record_id}", response_model=ExperimentRead, summary="编辑实验记录")
def update_experiment(
    record_id: UUID,
    payload: ExperimentUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentRead:
    """编辑实验记录，只改传上来的字段。"""
    record = service.update_record(db, user=user, record_id=record_id, payload=payload)
    return ExperimentRead.model_validate(record)


@router.delete("/{record_id}", summary="删除实验记录")
def delete_experiment(
    record_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, bool]:
    """删除实验记录。"""
    service.delete_record(db, user=user, record_id=record_id)
    return {"ok": True}


@router.post(
    "/{record_id}/figures",
    response_model=ExperimentRead,
    summary="给实验记录上传一张图表",
)
def upload_figure(
    record_id: UUID,
    file: Annotated[UploadFile, File(description="PNG / JPG / WEBP，≤10MB")],
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentRead:
    """上传实验图表（左栏「我的实验数据+图表」）。

    图存 storage，记录里只追加 `{key, name, size}` 引用。
    返回更新后的整条记录，前端直接替换本地状态即可，不必再查一次。
    """
    record = experiment_figure.add_figure(
        db,
        user=user,
        record_id=record_id,
        stream=file.file,
        filename=file.filename or "",
    )
    return ExperimentRead.model_validate(record)


@router.delete(
    "/{record_id}/figures",
    response_model=ExperimentRead,
    summary="删除实验记录的一张图表",
)
def delete_figure(
    record_id: UUID,
    key: Annotated[str, Query(description="上传时返回的存储键")],
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentRead:
    """按存储键删除一张图表，同时清理磁盘文件。

    key 走 query 而不是 body：`DELETE` 带 body 在部分代理/客户端上会被丢掉。
    """
    record = experiment_figure.remove_figure(
        db, user=user, record_id=record_id, key=key
    )
    return ExperimentRead.model_validate(record)


@router.post(
    "/{record_id}/compare",
    response_model=ExperimentCompareResponse,
    summary="与文献同指标数值对比",
)
def compare_experiment(
    record_id: UUID,
    payload: ExperimentCompareRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentCompareResponse:
    """把我的实验指标与文献里的同指标数值并列对比。

    抽不到就返回空行并在 notes 里说明原因，不会编造数值。
    """
    record = service.get_visible_record(db, user=user, record_id=record_id)
    document_ids = payload.document_ids if payload else []
    result = experiment_compare.compare(
        db,
        user=user,
        record=record,
        document_ids=document_ids or None,
    )
    return ExperimentCompareResponse.model_validate(result)


@router.post(
    "/{record_id}/advice",
    response_model=ExperimentAdviceResponse,
    summary="差距分析与参数调整建议",
)
def get_experiment_advice(
    record_id: UUID,
    payload: ExperimentCompareRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentAdviceResponse:
    """基于与文献的对比结果，给出逐指标的调整方向。

    文献里抽不到可比数值时不调用大模型，直接返回 skipped=True 与原因。
    """
    record = service.get_visible_record(db, user=user, record_id=record_id)
    document_ids = payload.document_ids if payload else []

    try:
        result = experiment_advice.build_advice(
            db,
            user=user,
            record=record,
            document_ids=document_ids or None,
        )
    except LLMJsonError as exc:
        status = {"not_configured": 503, "network": 504}.get(exc.kind, 502)
        raise ApiError(
            status, "EXPERIMENT_ADVICE_FAILED", f"差距分析失败：{exc}"
        ) from exc

    return ExperimentAdviceResponse.model_validate(result)
