"""实验记录接口（菜单 #6 左栏）。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.errors import ApiError
from app.models.user import User
from app.schemas.experiment import (
    ExperimentAdviceResponse,
    ExperimentAttachmentRead,
    ExperimentCompareRequest,
    ExperimentCompareResponse,
    ExperimentCreate,
    ExperimentListResponse,
    ExperimentRead,
    ExperimentStepsPayload,
    ExperimentUpdate,
    StepsFromPlanPayload,
)
from app.services import project_scope
from app.services import experiment as service
from app.services import experiment_advice, experiment_attachment, experiment_compare, experiment_figure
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


@router.get(
    "/{record_id}/revisions",
    response_model=list[dict],
    summary="修改留痕全量（最新在前）",
)
def list_revisions(
    record_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict]:
    """这条记录的全部修改留痕，**时间倒序**（最新的在最前）。

    列表接口里的 `revisions` 只带最近 5 条（那一栏放不下更多）；
    要看完整历史用这个。
    """
    from app.services import experiment_revision as revision

    record = service.get_visible_record(db, user=user, record_id=record_id)
    return revision.to_display(record.revisions, limit=revision.MAX_REVISIONS)


# ---------------- 附件（B5-21） ----------------
#
# ## 为什麼单独一组端点而不是复用 figure 的
#
# 图表（`figure_refs`）与附件（`experiment_attachments`）的**安全要求不同**：
# 图表只有 png/jpg/webp，内联返回没有执行风险；附件有 csv/txt/zip，
# 内联返回等于把「上传一个 HTML 改名成 .csv」变成存储型 XSS。
# 所以附件必须走**强制下载**端点（`Content-Disposition: attachment` + `nosniff`）。


@router.get(
    "/{record_id}/attachments",
    response_model=list[ExperimentAttachmentRead],
    summary="实验记录的附件列表",
)
def list_attachments(
    record_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ExperimentAttachmentRead]:
    """列出附件（读口径：admin 可看别人的记录）。"""
    record = service.get_visible_record(db, user=user, record_id=record_id)
    rows = experiment_attachment.list_attachments(db, record.id)
    return [ExperimentAttachmentRead.model_validate(row) for row in rows]


@router.post(
    "/{record_id}/attachments",
    response_model=ExperimentAttachmentRead,
    status_code=201,
    summary="给实验记录上传一个附件",
)
def upload_attachment(
    record_id: UUID,
    file: Annotated[UploadFile, File(description="csv / xlsx / pdf / txt / zip，≤50MB")],
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentAttachmentRead:
    """上传附件。

    白名单 `.csv/.xlsx/.pdf/.txt/.zip`；单文件 ≤50 MB；`.zip` 只存不解压，
    会在落盘后读中央目录判体积与压缩比（疑似炸弹直接拒绝并删掉已落盘文件）。
    """
    row = experiment_attachment.add_attachment(
        db,
        user=user,
        record_id=record_id,
        stream=file.file,
        filename=file.filename or "",
        content_type=file.content_type,
    )
    return ExperimentAttachmentRead.model_validate(row)


@router.delete(
    "/{record_id}/attachments/{attachment_id}",
    summary="删除一个附件",
)
def delete_attachment(
    record_id: UUID,
    attachment_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, bool]:
    """删除附件（写口径：严格 owner）。行与磁盘文件一起删。"""
    experiment_attachment.delete_attachment(
        db, user=user, record_id=record_id, attachment_id=attachment_id
    )
    return {"ok": True}


@router.get(
    "/{record_id}/attachments/{attachment_id}/file",
    response_class=FileResponse,
    summary="下载一个附件（强制下载）",
)
def download_attachment(
    record_id: UUID,
    attachment_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> FileResponse:
    """把附件作为**下载**返回，不在浏览器里渲染。

    ## 三个响应头缺一不可

    - `Content-Disposition: attachment` —— 强制下载。缺了它，浏览器会按
      `media_type` 决定：`text/html` 渲染成页面、`image/svg+xml` 渲染成图，
      两者的 `<script>` 都在本站域下执行（存储型 XSS）。
    - `X-Content-Type-Options: nosniff` —— 禁止浏览器按内容猜类型。
      缺了它，即使声明 `application/octet-stream`，IE/旧版 Chromium 仍可能嗅探。
    - `media_type=application/octet-stream` —— 不暴露真实类型。

    ## 为什么文件名要过 `Path(...).name`

    上传时的 filename 由客户端给，可能含 `../` 或反斜杠。直接塞进 header
    既会乱码，也可能被解释成路径。`Path(x).name` 只留最后一段。
    """
    # 读口径：admin 能看别人的实验，也就能取它的原始数据（与列表一致）
    record = service.get_visible_record(db, user=user, record_id=record_id)
    row = db.get(experiment_attachment.ExperimentAttachment, attachment_id)
    if row is None or row.record_id != record.id:
        raise ApiError(404, "ATTACHMENT_NOT_FOUND", "附件不存在")

    path = experiment_attachment.file_path_of(row)
    if not path.is_file():
        raise ApiError(404, "FILE_NOT_AVAILABLE", "附件文件缺失，可能已被清理")

    safe_name = Path(row.filename or path.name).name or path.name
    return FileResponse(
        path,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(safe_name)}",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/{record_id}/steps:from-plan",
    response_model=ExperimentRead,
    summary="把实验方案转成执行步骤",
)
def steps_from_plan(
    record_id: UUID,
    payload: StepsFromPlanPayload,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentRead:
    """按方案生成 5 条可勾步骤，整份替换现有步骤。

    替换而不是追加：重选方案时两套参数并排堆着，做实验容易按错 ——
    那比"多删几条步骤"严重。前端在已有步骤时会先确认一次。

    方案里没有参数取值时，对应的步骤会如实写「方案未给出，需人工补齐」，
    不会编一个数字出来。
    """
    record = service.steps_from_plan(
        db, user=user, record_id=record_id, plan_id=payload.plan_id
    )
    return ExperimentRead.model_validate(record)


@router.patch(
    "/{record_id}/steps",
    response_model=ExperimentRead,
    summary="整份替换执行步骤",
)
def update_steps(
    record_id: UUID,
    payload: ExperimentStepsPayload,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExperimentRead:
    """整份替换步骤列表；`done_at` 由服务端按「false → true」写入，前端传了也覆盖。

    整份替换而不是单步勾选：五个写入口会有五处权限校验与五套时间逻辑，
    而 `done_at` 的判定只该存在一个地方。
    """
    record = service.update_steps(
        db,
        user=user,
        record_id=record_id,
        # `mode="json"`：把 `done_at` 序列化成 ISO 字符串。`steps` 是 JSON 列，
        # 直接塞 datetime 会在 commit 时抛「not JSON serializable」。
        steps=[item.model_dump(mode="json") for item in payload.steps],
    )
    return ExperimentRead.model_validate(record)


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
