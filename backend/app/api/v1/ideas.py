"""科研 Idea 接口（FR3.1 生成与评分 / FR3.2 分类推送 / FR3.3 收藏评论 / FR3.4 导出）。

可见性与权限：
- 可见：管理员全部；创建者本人全部；**已发布**的 Idea 对已审核会员可见（访客除外）；
- 修改/发布：仅创建者或管理员；
- 生成需要配置大模型，未配置时返回 `422 MODEL_NOT_CONFIGURED`（不会用规则拼凑内容冒充模型输出）。

路由顺序说明：`/stats` 与 `/subscription` 为静态路径，必须声明在 `/{idea_id}` 之前。

异步（B2-7）：`POST /ideas?async=true` 返回 202 + job_id。IDEA 是单次大模型
调用 + 确定性评分，40–90 秒；同步等在这段时间里刷新就会丢（行先建出来、
内容永远是空），所以前端走 job + 浮窗。
"""

import json
import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction, AuditResult
from app.models.idea import Idea, IdeaFeedback, IdeaPush
from app.models.job import JobKind, JobStatus
from app.models.user import User, UserRole
from app.schemas.job import JobAccepted
from app.schemas.idea import (
    GenerateIdeaRequest,
    IdeaFeedbackPublic,
    IdeaFeedbackRequest,
    IdeaPage,
    IdeaPublic,
    IdeaPublishResult,
    IdeaPushPublic,
    IdeaStats,
    IdeaSubscriptionPublic,
    IdeaSubscriptionUpdateRequest,
    IdeaToPlanRequest,
    IdeaToPlanResult,
    IdeaUpdateRequest,
)
from app.services import ideas
from app.services import job_runner
from app.services import jobs as jobs_service
from app.services import plan_from_idea as plan_service
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ideas", tags=["科研 IDR（FR3）"])


def _owner_display(db: Session, owner_id: uuid.UUID) -> str | None:
    owner = db.get(User, owner_id)
    if owner is None:
        return None
    return owner.full_name or owner.username


def _to_public(db: Session, idea: Idea) -> IdeaPublic:
    data = IdeaPublic.model_validate(idea)
    data.owner_display_name = _owner_display(db, idea.owner_id)
    return data


def _get_idea(
    db: Session,
    user: User,
    idea_id: uuid.UUID,
    *,
    for_modify: bool = False,
    request: Request | None = None,
) -> Idea:
    """按可见范围读取 Idea；不可见按不存在处理，越权修改写明原因并留痕。"""
    idea = db.get(Idea, idea_id)
    if idea is None or not ideas.is_visible(user, idea):
        raise ApiError(404, "IDEA_NOT_FOUND", "Idea 不存在或您无权访问")

    if for_modify and not ideas.can_modify(user, idea):
        if request is not None:
            record_audit(
                db,
                action=AuditAction.permission_denied,
                result=AuditResult.denied,
                actor=user,
                target_type="idea",
                target_id=idea.id,
                reason="尝试操作他人 Idea",
                request=request,
            )
        raise ApiError(403, "PERMISSION_DENIED", "只能操作自己创建的 Idea")
    return idea


#: job.error_code → HTTP 状态码（同步模式要翻回改造前的状态码）。
#: `MODEL_NOT_CONFIGURED` 必须是 422：前端据它显示「去 .env 配模型」，
#: 翻成 502 就只剩「稍后重试」—— 那个按钮永远不会成功。
_IDEA_ERROR_STATUS: dict[str, int] = {
    "MODEL_NOT_CONFIGURED": 422,
    "NO_DOCUMENTS": 422,
    "NO_CHUNKS": 422,
    "LLM_CALL_FAILED": 502,
}


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="生成科研 IDR（含可解释评分与可溯源相关文献）",
    response_model=None,
    responses={
        201: {"model": IdeaPublic, "description": "同步模式：直接返回研究方案"},
        202: {"model": JobAccepted, "description": "异步模式：返回任务 id，轮询 GET /jobs/{id}"},
    },
)
def generate_idea(
    payload: GenerateIdeaRequest,
    request: Request,
    background: BackgroundTasks,
    async_mode: bool = Query(
        default=False,
        alias="async",
        description="true = 立即返回 202 + job_id，后台生成；false = 同步等待（旧行为）",
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """基于文献片段生成 Idea；未配置大模型时返回 `422 MODEL_NOT_CONFIGURED`。

    ## 两种模式（B2-7，2026-12-04）

    | `?async=` | 返回 | 何时用 |
    |---|---|---|
    | `false`（默认）| `201` + `IdeaPublic` | 脚本 / 测试 |
    | `true` | `202` + `JobAccepted` | 前端。40–90 秒的等待里刷新就丢结果 |

    异步模式下失败原因在 job 里（`error_code` 区分「去配模型」与「重试」）。
    注意 IDEA 的失败**会留一行 archived 记录**（`_fail` 的设计，便于排查），
    这与综述失败删行相反。
    """
    job = jobs_service.enqueue(
        db,
        owner=current_user,
        kind=JobKind.idea.value,
        title=f"生成研究方案：{payload.topic}"[:256],
        payload={
            "topic": payload.topic,
            "doc_ids": [str(item) for item in payload.doc_ids],
            "tag": payload.tag,
            "year": payload.year,
            "category": payload.category,
            "max_documents": payload.max_documents,
            "max_chunks": payload.max_chunks,
        },
        progress_total=3,
    )

    if async_mode:
        background.add_task(job_runner.run_job, job.id)
        accepted = JobAccepted(
            job_id=job.id,
            kind=job.kind,
            title=job.title,
            message="研究方案正在后台生成，可以关掉页面，回来再看",
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=jsonable_encoder(accepted),
        )

    job_runner.run_job(job.id, session=db)
    db.refresh(job)
    if job.status == JobStatus.failed.value:
        raise ApiError(
            _IDEA_ERROR_STATUS.get(job.error_code or "", 500),
            job.error_code or "IDEA_FAILED",
            job.error or "研究方案生成失败",
        )
    if job.status == JobStatus.cancelled.value:
        raise ApiError(409, "JOB_CANCELLED", "任务已取消")
    if not job.result_ref:
        raise ApiError(500, "NO_RESULT", "任务成功但没有结果，属于实现缺陷，请反馈")
    idea = db.get(Idea, uuid.UUID(job.result_ref))
    if idea is None:
        raise ApiError(500, "NO_RESULT", "任务结果已不存在")
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_to_public(db, idea)),
    )


@router.get("/stats", response_model=IdeaStats, summary="Idea 与反馈统计")
def get_stats(
    scope: str = Query(default="mine", pattern="^(mine|all)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IdeaStats:
    """统计口径：「可用」= 被收藏过或人工评分均值 ≥3.5（仅人工反馈，不含模型自评）。"""
    if scope == "all" and current_user.role != UserRole.admin.value:
        raise ApiError(403, "PERMISSION_DENIED", "只有管理员可以查看全所统计")
    return IdeaStats(
        **ideas.feedback_stats(db, owner_id=current_user.id if scope == "mine" else None)
    )


@router.get("/subscription", response_model=IdeaSubscriptionPublic, summary="我的 Idea 订阅偏好")
def get_subscription(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IdeaSubscriptionPublic:
    """读取（不存在则创建）当前用户的订阅偏好。"""
    subscription = ideas.get_or_create_subscription(db, current_user)
    return IdeaSubscriptionPublic.model_validate(subscription)


@router.patch("/subscription", response_model=IdeaSubscriptionPublic, summary="更新订阅偏好")
def update_subscription(
    payload: IdeaSubscriptionUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IdeaSubscriptionPublic:
    """更新标签/分类订阅；发布的 Idea 将按匹配结果推送（FR3.2）。"""
    subscription = ideas.get_or_create_subscription(db, current_user)
    ideas.update_subscription(
        db,
        subscription=subscription,
        actor=current_user,
        tags=payload.tags,
        categories=payload.categories,
        enabled=payload.enabled,
        request=request,
    )
    return IdeaSubscriptionPublic.model_validate(subscription)


@router.get("", response_model=IdeaPage, summary="Idea 列表")
def list_ideas(
    q: str | None = Query(default=None, max_length=200, description="标题/概述/问题关键词"),
    category: str | None = Query(default=None, max_length=64),
    tag: str | None = Query(default=None, max_length=64),
    status_filter: str | None = Query(default=None, alias="status", max_length=16),
    mine: bool = Query(default=False),
    favorites: bool = Query(default=False, description="仅看我收藏的"),
    min_score: float | None = Query(default=None, ge=0, le=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IdeaPage:
    """列出可见 Idea（按综合评分与创建时间倒序）。"""
    conditions = [ideas.visible_condition(current_user)]
    if mine:
        conditions.append(Idea.owner_id == current_user.id)
    if status_filter:
        conditions.append(Idea.status == status_filter)
    if category:
        conditions.append(Idea.category == category)
    if tag:
        from app.services.metadata.dedup import tag_search_pattern

        conditions.append(Idea.tags_text.like(tag_search_pattern(tag)))
    if min_score is not None:
        conditions.append(Idea.score_total >= min_score)
    if favorites:
        conditions.append(
            Idea.id.in_(
                select(IdeaFeedback.idea_id).where(
                    IdeaFeedback.user_id == current_user.id,
                    IdeaFeedback.is_favorite.is_(True),
                )
            )
        )
    if q:
        pattern = f"%{q.strip()}%"
        conditions.append(
            or_(Idea.title.ilike(pattern), Idea.summary.ilike(pattern), Idea.problem.ilike(pattern))
        )

    total = db.scalar(select(func.count()).select_from(Idea).where(*conditions)) or 0
    rows = db.scalars(
        select(Idea)
        .where(*conditions)
        .order_by(Idea.score_total.desc(), Idea.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return IdeaPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[_to_public(db, row) for row in rows],
    )


@router.get("/{idea_id}", response_model=IdeaPublic, summary="Idea 详情")
def get_idea(
    idea_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IdeaPublic:
    """读取 Idea 详情（含评分依据与可溯源相关文献）。"""
    return _to_public(db, _get_idea(db, current_user, idea_id))


@router.patch("/{idea_id}", response_model=IdeaPublic, summary="人工修订 Idea")
def update_idea(
    idea_id: uuid.UUID,
    payload: IdeaUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IdeaPublic:
    """人工修订标题/分类/标签/正文（仅创建者或管理员）。"""
    idea = _get_idea(db, current_user, idea_id, for_modify=True, request=request)
    ideas.update_idea(
        db,
        idea=idea,
        actor=current_user,
        changes=payload.model_dump(exclude_unset=True),
        request=request,
    )
    return _to_public(db, idea)


@router.post("/{idea_id}/publish", response_model=IdeaPublishResult, summary="发布并按订阅推送")
def publish_idea(
    idea_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IdeaPublishResult:
    """发布 Idea：对已审核会员可见，并按订阅标签/分类逐条记录推送结果。"""
    idea = _get_idea(db, current_user, idea_id, for_modify=True, request=request)
    idea, pushes = ideas.publish_idea(db, idea=idea, actor=current_user, request=request)

    matched_users = len({push.user_id for push in pushes})
    skipped_email = sum(1 for push in pushes if push.status == "skipped")
    message = f"已发布；按订阅匹配 {matched_users} 位会员，生成 {len(pushes)} 条推送记录"
    if skipped_email:
        message += f"（其中 {skipped_email} 条邮件推送因未配置 SMTP 被跳过）"

    return IdeaPublishResult(
        idea=_to_public(db, idea),
        pushes=[IdeaPushPublic.model_validate(push) for push in pushes],
        message=message,
    )


@router.post("/{idea_id}/feedback", response_model=IdeaFeedbackPublic, summary="收藏/评分/评论")
def submit_feedback(
    idea_id: uuid.UUID,
    payload: IdeaFeedbackRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IdeaFeedbackPublic:
    """写入反馈（收藏、1—5 分评分、评论可分别提交）。"""
    if payload.is_favorite is None and payload.rating is None and payload.comment is None:
        raise ApiError(422, "NOTHING_TO_UPDATE", "请至少提交收藏、评分或评论之一")
    idea = _get_idea(db, current_user, idea_id)
    feedback = ideas.upsert_feedback(
        db,
        idea=idea,
        actor=current_user,
        is_favorite=payload.is_favorite,
        rating=payload.rating,
        comment=payload.comment,
        request=request,
    )
    data = IdeaFeedbackPublic.model_validate(feedback)
    data.user_display_name = _owner_display(db, feedback.user_id)
    return data


@router.get(
    "/{idea_id}/feedbacks", response_model=list[IdeaFeedbackPublic], summary="反馈列表"
)
def list_feedbacks(
    idea_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[IdeaFeedbackPublic]:
    """查看某条 Idea 的收藏/评分/评论（供闭环反馈与迭代决策使用）。"""
    idea = _get_idea(db, current_user, idea_id)
    rows = db.scalars(
        select(IdeaFeedback)
        .where(IdeaFeedback.idea_id == idea.id)
        .order_by(IdeaFeedback.updated_at.desc())
    ).all()
    result: list[IdeaFeedbackPublic] = []
    for row in rows:
        data = IdeaFeedbackPublic.model_validate(row)
        data.user_display_name = _owner_display(db, row.user_id)
        result.append(data)
    return result


@router.get("/{idea_id}/pushes", response_model=list[IdeaPushPublic], summary="推送记录")
def list_pushes(
    idea_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[IdeaPushPublic]:
    """查看推送记录（通道、匹配到的标签、结果与原因）。"""
    idea = _get_idea(db, current_user, idea_id)
    rows = db.scalars(
        select(IdeaPush).where(IdeaPush.idea_id == idea.id).order_by(IdeaPush.created_at)
    ).all()
    return [IdeaPushPublic.model_validate(row) for row in rows]


@router.get("/{idea_id}/export", summary="导出 Idea（Markdown / JSON）")
def export_idea(
    idea_id: uuid.UUID,
    request: Request,
    format: str = Query(default="markdown", pattern="^(markdown|json)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """导出 Idea：Markdown（含评分依据与引用字符区间）或 JSON。"""
    idea = _get_idea(db, current_user, idea_id)
    feedbacks = list(
        db.scalars(select(IdeaFeedback).where(IdeaFeedback.idea_id == idea.id)).all()
    )

    record_audit(
        db,
        action=AuditAction.idea_export,
        actor=current_user,
        target_type="idea",
        target_id=idea.id,
        detail={"format": format},
        request=request,
    )

    if format == "json":
        payload = _to_public(db, idea).model_dump(mode="json")
        payload["feedbacks"] = [
            IdeaFeedbackPublic.model_validate(item).model_dump(mode="json") for item in feedbacks
        ]
        return Response(
            content=json.dumps(payload, ensure_ascii=False, indent=2),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="idea-{idea.id}.json"'},
        )

    markdown = ideas.render_idea_markdown(idea, feedbacks)
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="idea-{idea.id}.md"'},
    )


@router.post(
    "/{idea_id}/to-plan",
    response_model=IdeaToPlanResult,
    status_code=status.HTTP_201_CREATED,
    summary="由 Idea 生成实验方案草稿（C-3）",
)
def idea_to_plan(
    idea_id: uuid.UUID,
    payload: IdeaToPlanRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IdeaToPlanResult:
    """把 Idea 的自然语言内容搬进实验方案，并返回仍需补全的项。

    刻意不自动生成参数组合：那需要材料与工艺的量化判断，编造出来的"推荐参数"
    比没有更危险。返回 `missing` 让用户明确知道下一步该做什么。
    """
    plan, missing = plan_service.plan_from_idea(
        db,
        user=current_user,
        idea_id=idea_id,
        target_property=payload.target_property,
        material=payload.material,
        target_value=payload.target_value,
        target_direction=payload.target_direction,
    )
    record_audit(
        db,
        action=AuditAction.idea_to_plan,
        actor=current_user,
        target_type="experiment_plan",
        target_id=plan.id,
        detail={"idea_id": str(idea_id), "missing": len(missing)},
        request=request,
    )
    return IdeaToPlanResult(
        plan_id=plan.id,
        missing=missing,
        evidence_count=len(plan.evidence or []),
        message=(
            f"已生成方案草稿，仍有 {len(missing)} 项待补全"
            if missing
            else "方案草稿已生成，可直接使用"
        ),
    )


@router.delete("/{idea_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除 Idea")
def delete_idea(
    idea_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """删除 Idea（仅创建者或管理员），反馈与推送记录一并清理。

    硬删而非软删：软删需要加 `deleted_at` 列并让**所有**查询都记得过滤，
    漏一处就会出现「删了还看得见」；这里数据量小、审计留有痕迹，硬删更可控。
    """
    idea = _get_idea(db, current_user, idea_id, for_modify=True, request=request)
    # 先取出标题再删：删完对象就过期了，审计里想记「删的是哪条」就取不到
    title = idea.title
    ideas.delete_idea(db, idea=idea)

    record_audit(
        db,
        action=AuditAction.idea_delete,
        actor=current_user,
        target_type="idea",
        target_id=idea_id,
        detail={"title": title},
        request=request,
    )
