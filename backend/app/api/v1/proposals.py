"""开题报告组装接口（P3，2026-12-16）。

前缀 `/proposals`。可见性：**仅本人**（个人开题材料，同文献矩阵、答辩模拟口径）。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/proposals` | 组装一份开题报告（选题方案必选，可带研究方案 / 综述 / 进度安排） |
| GET | `/proposals` | 我的开题报告列表 |
| GET | `/proposals/{id}` | 详情（6 章 + 参考文献） |
| DELETE | `/proposals/{id}` | 删除 |
| GET | `/proposals/{id}/export` | 导出 Word（.docx） |

**同步、不调模型**：组装是纯本地拼接 + 文献格式化成 GB/T 7714，通常 < 200ms。
所以没有 job、没有 `?async=`。
"""

import logging
import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction
from app.models.proposal import ProposalReport
from app.models.user import User
from app.schemas.proposal import ProposalCreate, ProposalDetail, ProposalSummary
from app.services import proposal as proposal_service
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/proposals", tags=["开题报告组装（P3）"])


def _get_report(db: Session, user: User, report_id: uuid.UUID) -> ProposalReport:
    report = db.get(ProposalReport, report_id)
    if report is None or report.owner_id != user.id:
        raise ApiError(404, "PROPOSAL_NOT_FOUND", "开题报告不存在或您无权访问")
    return report


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="组装一份开题报告（选题方案 → 7 章）",
)
def create_proposal(
    payload: ProposalCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """把已有材料按 7 章拼成一份开题报告。

    缺的章不报错：那一章写「【待补充】…去哪补」。选题方案本身不存在 / 不可见 → 404。
    """
    report = proposal_service.build_proposal(
        db,
        owner=current_user,
        topic_plan_id=payload.topic_plan_id,
        idea_id=payload.idea_id,
        review_id=payload.review_id,
        schedule_text=payload.schedule_text,
        title=payload.title,
    )
    record_audit(
        db,
        action=AuditAction.proposal_generate,
        actor=current_user,
        target_type="proposal_report",
        target_id=report.id,
        detail={
            "has_idea": payload.idea_id is not None,
            "has_review": payload.review_id is not None,
            "missing": sum(1 for item in report.sections or [] if item.get("status") == "missing"),
        },
        request=request,
    )
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(proposal_service.serialize(report)),
    )


@router.get("", response_model=list[ProposalSummary], summary="我的开题报告列表")
def list_proposals(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ProposalSummary]:
    rows = db.scalars(
        select(ProposalReport)
        .where(ProposalReport.owner_id == current_user.id)
        .order_by(ProposalReport.created_at.desc())
    ).all()
    return [ProposalSummary(**proposal_service.summary_of(item)) for item in rows]


@router.get("/{report_id}", response_model=ProposalDetail, summary="开题报告详情")
def get_proposal(
    report_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProposalDetail:
    report = _get_report(db, current_user, report_id)
    return ProposalDetail(**proposal_service.serialize(report))


@router.delete("/{report_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除开题报告")
def delete_proposal(
    report_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    report = _get_report(db, current_user, report_id)
    target_id = report.id
    db.delete(report)
    db.commit()
    record_audit(
        db,
        action=AuditAction.proposal_delete,
        actor=current_user,
        target_type="proposal_report",
        target_id=target_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{report_id}/export",
    summary="导出开题报告（Word .docx）",
    response_class=Response,
    responses={200: {"content": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document": {}}}},
)
def export_proposal(
    report_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    report = _get_report(db, current_user, report_id)
    content = proposal_service.to_docx(report)
    record_audit(
        db,
        action=AuditAction.proposal_export,
        actor=current_user,
        target_type="proposal_report",
        target_id=report.id,
        detail={"format": "docx"},
    )
    name = quote(f"{report.title[:60]}.docx")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename=proposal.docx; filename*=UTF-8''{name}"
        },
    )
