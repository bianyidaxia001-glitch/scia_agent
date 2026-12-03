"""AI 文献综述接口（FR2.5）。

可见性与权限：
- 综述可见范围：本人 + 管理员；
- 生成/删除：本人或管理员；
- 生成需要配置大模型（未配置时返回 `422 MODEL_NOT_CONFIGURED`，**不会用规则拼凑内容冒充模型输出**）。
"""

import logging
import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import Response
from sqlalchemy import func, or_, select, true
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction, AuditResult
from app.models.review import Review
from app.models.user import User, UserRole
from app.schemas.review import (
    CitationCheckPublic,
    GenerateReviewRequest,
    ReviewCitation,
    ReviewDetail,
    ReviewPage,
    ReviewPublic,
    ReviewSection,
)
from app.services import review as review_service
from app.services import review_export
from app.services.audit import record_audit
from app.services.llm_providers import default_model_name

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/reviews", tags=["文献综述（FR2.5）"])


def _visible_condition(user: User):
    """综述可见范围：管理员全部，其余仅本人。"""
    if user.role == UserRole.admin.value:
        return true()
    return or_(Review.owner_id == user.id)


def _owner_display(db: Session, owner_id: uuid.UUID) -> str | None:
    owner = db.get(User, owner_id)
    if owner is None:
        return None
    return owner.full_name or owner.username


def _to_public(db: Session, review: Review) -> ReviewPublic:
    data = ReviewPublic.model_validate(review)
    data.owner_display_name = _owner_display(db, review.owner_id)
    return data


def _section_citations(item: dict) -> list[str]:
    """章节引用键：正文中的 [K编号] 标记 + 显式 citations 字段（去重排序）。"""
    body = str(item.get("content") or "")
    keys = review_service.CITATION_RE.findall(body)
    declared = item.get("citations")
    if isinstance(declared, list):
        keys.extend(str(key) for key in declared if str(key))
    return sorted(set(keys))


def _to_detail(db: Session, review: Review) -> ReviewDetail:
    data = ReviewDetail.model_validate(review)
    data.owner_display_name = _owner_display(db, review.owner_id)

    content = review.content or {}
    sections = content.get("sections")
    if isinstance(sections, list):
        data.sections = [
            ReviewSection(
                heading=str(item.get("heading") or ""),
                content=str(item.get("content") or ""),
                citations=_section_citations(item),
            )
            for item in sections
            if isinstance(item, dict)
        ]

    table = content.get("comparison_table")
    data.comparison_table = table if isinstance(table, dict) else None

    timeline = content.get("timeline")
    data.timeline = [item for item in timeline if isinstance(item, dict)] if isinstance(timeline, list) else []

    gaps = content.get("research_gaps")
    data.research_gaps = [str(item) for item in gaps] if isinstance(gaps, list) else []

    citations = content.get("citations")
    if isinstance(citations, list):
        parsed: list[ReviewCitation] = []
        for item in citations:
            if not isinstance(item, dict):
                continue
            try:
                parsed.append(ReviewCitation.model_validate(item))
            except Exception:  # noqa: BLE001 - 历史数据字段缺失时跳过该条引用
                logger.warning("综述 %s 的引用条目字段不完整，已跳过", review.id)
        data.citations = parsed

    check = content.get("citation_check")
    if isinstance(check, dict):
        data.citation_check = CitationCheckPublic.model_validate(check)

    # 论断级审计（R9，2026-12-03）
    claim_audit = content.get("claim_audit")
    data.claim_audit = claim_audit if isinstance(claim_audit, dict) else None

    retrieval_mode = content.get("retrieval_mode")
    data.retrieval_mode = str(retrieval_mode) if retrieval_mode else None
    return data


def _get_review(
    db: Session,
    user: User,
    review_id: uuid.UUID,
    *,
    for_modify: bool = False,
    request: Request | None = None,
) -> Review:
    """按可见范围读取综述；不可见按不存在处理。"""
    review = db.get(Review, review_id)
    if review is None:
        raise ApiError(404, "REVIEW_NOT_FOUND", "综述不存在")

    is_owner = review.owner_id == user.id
    is_admin = user.role == UserRole.admin.value
    if not (is_owner or is_admin):
        raise ApiError(404, "REVIEW_NOT_FOUND", "综述不存在")

    if for_modify and not (is_owner or is_admin):
        if request is not None:
            record_audit(
                db,
                action=AuditAction.permission_denied,
                result=AuditResult.denied,
                actor=user,
                target_type="review",
                target_id=review.id,
                reason="尝试操作他人综述",
                request=request,
            )
        raise ApiError(403, "PERMISSION_DENIED", "只能操作自己的综述")
    return review


@router.post(
    "",
    response_model=ReviewDetail,
    status_code=status.HTTP_201_CREATED,
    summary="生成文献综述（含引用校验）",
)
def generate_review(
    payload: GenerateReviewRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReviewDetail:
    """基于文献库片段生成综述，并返回引用校验结果（可溯源率与不可溯源章节）。

    未配置大模型时返回 `422 MODEL_NOT_CONFIGURED`——系统不会用规则拼凑内容冒充模型输出。
    """
    review = review_service.generate_review(
        db,
        actor=current_user,
        topic=payload.topic,
        doc_ids=payload.doc_ids or None,
        tag=payload.tag,
        year=payload.year,
        max_documents=payload.max_documents,
        max_chunks=payload.max_chunks,
        request=request,
    )
    return _to_detail(db, review)


@router.get("", response_model=ReviewPage, summary="综述列表")
def list_reviews(
    status_filter: str | None = Query(default=None, alias="status", max_length=20),
    mine: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReviewPage:
    """列出可见综述。"""
    conditions = [_visible_condition(current_user)]
    if status_filter:
        conditions.append(Review.status == status_filter)
    if mine:
        conditions.append(Review.owner_id == current_user.id)

    total = db.scalar(select(func.count()).select_from(Review).where(*conditions)) or 0
    rows = db.scalars(
        select(Review)
        .where(*conditions)
        .order_by(Review.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return ReviewPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[_to_public(db, row) for row in rows],
    )


@router.get("/{review_id}", response_model=ReviewDetail, summary="综述详情")
def get_review(
    review_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReviewDetail:
    """读取综述详情（含章节、对比表、时间线、研究空白、引用与校验结果）。"""
    return _to_detail(db, _get_review(db, current_user, review_id))


@router.delete("/{review_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除综述")
def delete_review(
    review_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """删除综述。"""
    review = _get_review(db, current_user, review_id, for_modify=True, request=request)
    topic = review.topic
    review_service.delete_review(db, review)

    record_audit(
        db,
        action=AuditAction.review_delete,
        actor=current_user,
        target_type="review",
        target_id=review_id,
        detail={"topic": topic},
        request=request,
    )


@router.get("/meta/model", summary="模型配置状态（前端据此提示是否可生成）")
def get_model_status(current_user: User = Depends(get_current_user)) -> dict:
    """返回模型配置状态与提示词版本，便于前端在未配置时给出可操作指引。"""
    settings = get_settings()
    from app.services import prompts

    return {
        "llm_configured": settings.llm_configured,
        # 真实会调用的模型（LLM_PROVIDERS 第一个），不是旧单模型配置 settings.LLM_MODEL
        "model": default_model_name(),
        "prompt_version": prompts.PROMPT_VERSION,
        "message": (
            "已配置大模型，可生成综述"
            if settings.llm_configured
            else "未配置大模型：请在 .env 中设置 LLM_BASE_URL 与 LLM_MODEL（本地 vLLM/Ollama 的 OpenAI 兼容端点）"
        ),
    }


@router.get(
    "/{review_id}/export",
    summary="导出综述（Word / LaTeX）",
)
def export_review(
    review_id: uuid.UUID,
    request: Request,
    format: str = Query(default="docx", pattern="^(docx|latex)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """把综述导出为 .docx 或 .tex 片段。

    LaTeX 输出是可粘贴进论文的正文片段，不是完整可编译文档——这一点在文件名与
    导出说明里都保持一致，避免使用者误以为拿到的是成品。
    """
    review = _get_review(db, current_user, review_id)

    if format == "latex":
        text = review_export.to_latex(review)
        record_audit(
            db,
            action=AuditAction.review_export,
            actor=current_user,
            target_type="review",
            target_id=review_id,
            detail={"format": "latex", "chars": len(text)},
            request=request,
        )
        return Response(
            content=text,
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": "attachment; filename=review.tex; filename*=UTF-8''review.tex"
            },
        )

    data = review_export.to_docx(review)
    record_audit(
        db,
        action=AuditAction.review_export,
        actor=current_user,
        target_type="review",
        target_id=review_id,
        detail={"format": "docx", "bytes": len(data)},
        request=request,
    )
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": "attachment; filename=review.docx; filename*=UTF-8''review.docx"
        },
    )
