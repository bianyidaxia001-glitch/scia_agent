"""闭环反馈与迭代学习接口（FR4.1—FR4.4）。

权限划分：
- 会员：提交/查看自己的反馈、查看自己的偏好库、读取迭代日志与实验（透明可查）、获取本人在实验中的分流；
- 管理员：反馈统计与覆盖率、创建/开始/评估/采纳/回滚实验、人工干预（修正标签/重建索引/再校准/导出样本）。

路由顺序说明：静态路径（如 `/experiments/overview`）必须声明在 `/{experiment_id}` 之前。
"""

import logging
import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_admin
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.feedback import FeedbackTargetType, Intervention, IterationComponent
from app.models.user import User
from app.schemas.feedback import (
    AdoptRequest,
    AssignmentPublic,
    CoverageResult,
    ExperimentCreateRequest,
    ExperimentEvaluationPublic,
    ExperimentOverview,
    ExperimentPage,
    ExperimentPublic,
    ExportSamplesRequest,
    FeedbackPage,
    FeedbackPublic,
    FeedbackStats,
    FeedbackSubmitRequest,
    InterventionPublic,
    IterationCreateRequest,
    IterationLogPublic,
    PreferencePublic,
    PreferenceSummary,
    ReasonRequest,
    ReindexRequest,
    RollbackRequest,
    SampleExportResult,
    TagFixRequest,
    VariantPublic,
)
from app.services import feedback as feedback_service
from app.services import intervention as intervention_service
from app.services import iteration as iteration_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["闭环反馈与迭代（FR4）"])


def _display(db: Session, user_id: uuid.UUID) -> str | None:
    user = db.get(User, user_id)
    if user is None:
        return None
    return user.full_name or user.username


def _feedback_public(db: Session, item) -> FeedbackPublic:
    data = FeedbackPublic.model_validate(item)
    data.user_display_name = _display(db, item.user_id)
    return data


def _experiment_public(db: Session, experiment, with_variants: bool = True) -> ExperimentPublic:
    data = ExperimentPublic.model_validate(experiment)
    if with_variants:
        _, variants = iteration_service.get_experiment(db, experiment.id)
        data.variants = [VariantPublic.model_validate(item) for item in variants]
    return data


# --------------------------------------------------------------------------------------
# 反馈（FR4.1 / FR4.2）
# --------------------------------------------------------------------------------------


@router.post(
    "/feedback",
    response_model=FeedbackPublic,
    status_code=status.HTTP_201_CREATED,
    summary="提交反馈（有用/无用/不可行/理解错误等）",
)
def submit_feedback(
    payload: FeedbackSubmitRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FeedbackPublic:
    """对 Idea / 综述 / 简报 / 文献 / 检索命中提交或更新反馈（幂等）。"""
    item = feedback_service.submit_feedback(
        db,
        actor=current_user,
        target_type=payload.target_type.value,
        target_id=payload.target_id,
        verdict=payload.verdict.value,
        reason_tags=payload.reason_tags,
        comment=payload.comment,
        context=payload.context,
        request=request,
    )
    return _feedback_public(db, item)


@router.get("/feedback/stats", response_model=FeedbackStats, summary="反馈统计（管理员）")
def feedback_stats(
    component: IterationComponent | None = Query(default=None),
    target_type: FeedbackTargetType | None = Query(default=None),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> FeedbackStats:
    """统计口径：有用率 = 有用反馈 / 反馈总数；结构化存储率 = 含原因标签或自由文本的占比。"""
    return FeedbackStats(
        **feedback_service.feedback_stats(
            db,
            component=component.value if component else None,
            target_type=target_type.value if target_type else None,
        )
    )


@router.get("/feedback/coverage", response_model=CoverageResult, summary="反馈覆盖率（管理员）")
def feedback_coverage(
    target_type: FeedbackTargetType = Query(..., description="idea / review / brief / document"),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CoverageResult:
    """覆盖率 = 有明确结论的目标数 / 目标总数。"""
    return CoverageResult(**feedback_service.coverage(db, target_type=target_type.value))


@router.get("/feedback", response_model=FeedbackPage, summary="反馈列表")
def list_feedback(
    target_type: FeedbackTargetType | None = Query(default=None),
    target_id: uuid.UUID | None = Query(default=None),
    verdict: str | None = Query(default=None, max_length=32),
    component: IterationComponent | None = Query(default=None),
    mine: bool = Query(default=False, description="管理员可选仅看自己"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FeedbackPage:
    """普通用户只能看到自己的反馈；管理员可查看全部。"""
    total, rows = feedback_service.list_feedback(
        db,
        user=current_user,
        target_type=target_type.value if target_type else None,
        target_id=target_id,
        verdict=verdict,
        component=component.value if component else None,
        mine=mine,
        page=page,
        page_size=page_size,
    )
    return FeedbackPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[_feedback_public(db, item) for item in rows],
    )


@router.get("/preferences", response_model=list[PreferencePublic], summary="我的结构化偏好库")
def list_preferences(
    dimension: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[PreferencePublic]:
    """读取偏好库（按权重绝对值倒序）。"""
    rows = feedback_service.list_preferences(db, user=current_user, dimension=dimension, limit=limit)
    return [PreferencePublic.model_validate(item) for item in rows]


@router.get("/preferences/summary", response_model=PreferenceSummary, summary="偏好库概览")
def preference_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PreferenceSummary:
    """各维度条目数与正/负信号计数。"""
    return PreferenceSummary(**feedback_service.preference_summary(db, user=current_user))


# --------------------------------------------------------------------------------------
# 迭代日志（FR4.3）
# --------------------------------------------------------------------------------------


@router.post(
    "/iterations",
    response_model=IterationLogPublic,
    status_code=status.HTTP_201_CREATED,
    summary="记录一次迭代（管理员）",
)
def create_iteration(
    payload: IterationCreateRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> IterationLogPublic:
    """记录「改了什么、依据什么、谁批的」。"""
    entry = iteration_service.record_iteration(
        db,
        actor=current_user,
        component=payload.component.value,
        change_summary=payload.change_summary,
        version_from=payload.version_from,
        version_to=payload.version_to,
        evidence=payload.evidence,
        request=request,
    )
    return IterationLogPublic.model_validate(entry)


@router.get("/iterations", response_model=list[IterationLogPublic], summary="迭代日志（可查）")
def list_iterations(
    component: IterationComponent | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[IterationLogPublic]:
    """所有登录用户可查看迭代日志，保证「迭代有据可查」。"""
    rows = iteration_service.list_iterations(
        db, component=component.value if component else None, limit=limit
    )
    return [IterationLogPublic.model_validate(item) for item in rows]


# --------------------------------------------------------------------------------------
# A/B 实验（FR4.3）
# --------------------------------------------------------------------------------------


@router.get("/experiments/overview", response_model=ExperimentOverview, summary="实验总览（管理员）")
def experiment_overview(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExperimentOverview:
    return ExperimentOverview(**iteration_service.experiment_overview(db))


@router.post(
    "/experiments",
    response_model=ExperimentPublic,
    status_code=status.HTTP_201_CREATED,
    summary="创建 A/B 实验（管理员）",
)
def create_experiment(
    payload: ExperimentCreateRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExperimentPublic:
    """创建实验：至少 2 个变体，必须且仅有一个对照组。"""
    experiment, variants = iteration_service.create_experiment(
        db,
        actor=current_user,
        name=payload.name,
        component=payload.component.value,
        variants=[item.model_dump() for item in payload.variants],
        metric=payload.metric,
        min_improvement=payload.min_improvement,
        notes=payload.notes,
        request=request,
    )
    data = ExperimentPublic.model_validate(experiment)
    data.variants = [VariantPublic.model_validate(item) for item in variants]
    return data


@router.get("/experiments", response_model=ExperimentPage, summary="实验列表")
def list_experiments(
    status_filter: str | None = Query(default=None, alias="status", max_length=16),
    limit: int = Query(default=50, ge=1, le=200),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExperimentPage:
    rows = iteration_service.list_experiments(db, status=status_filter, limit=limit)
    return ExperimentPage(
        total=len(rows), items=[_experiment_public(db, item, with_variants=False) for item in rows]
    )


@router.get("/experiments/{experiment_id}", response_model=ExperimentPublic, summary="实验详情")
def get_experiment(
    experiment_id: uuid.UUID,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExperimentPublic:
    experiment, _variants = iteration_service.get_experiment(db, experiment_id)
    return _experiment_public(db, experiment)


@router.post(
    "/experiments/{experiment_id}/start", response_model=ExperimentPublic, summary="开始实验（管理员）"
)
def start_experiment(
    experiment_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExperimentPublic:
    experiment, _variants = iteration_service.get_experiment(db, experiment_id)
    iteration_service.start_experiment(db, actor=current_user, experiment=experiment, request=request)
    return _experiment_public(db, experiment)


@router.post(
    "/experiments/{experiment_id}/assign",
    response_model=AssignmentPublic,
    summary="获取我在此实验中的分流",
)
def assign_me(
    experiment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AssignmentPublic:
    """确定性分流：同一用户在同一实验内稳定命中同一变体。"""
    experiment, variants = iteration_service.get_experiment(db, experiment_id)
    assignment = iteration_service.assign_variant(
        db, experiment=experiment, variants=variants, user=current_user
    )
    variant = next(item for item in variants if item.id == assignment.variant_id)
    return AssignmentPublic(
        experiment_id=experiment.id,
        variant_id=variant.id,
        variant_name=variant.name,
        is_control=variant.is_control,
        config=dict(variant.config or {}),
    )


@router.post(
    "/experiments/{experiment_id}/evaluate",
    response_model=ExperimentEvaluationPublic,
    summary="评估实验（管理员）",
)
def evaluate_experiment(
    experiment_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExperimentEvaluationPublic:
    """基于分流与反馈重算各变体指标，并给出是否达到采纳门槛的结论。"""
    experiment, _variants = iteration_service.get_experiment(db, experiment_id)
    evaluation = iteration_service.evaluate_experiment(
        db, actor=current_user, experiment=experiment, persist=True, request=request
    )
    return ExperimentEvaluationPublic(**evaluation.as_dict())


@router.post(
    "/experiments/{experiment_id}/adopt",
    response_model=InterventionPublic,
    summary="采纳变体（管理员）",
)
def adopt_variant(
    experiment_id: uuid.UUID,
    payload: AdoptRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> InterventionPublic:
    """采纳：写迭代日志、落地变量配置（如有）、留下可回滚快照。"""
    experiment, variants = iteration_service.get_experiment(db, experiment_id)
    variant = next((item for item in variants if item.id == payload.variant_id), None)
    if variant is None:
        raise ApiError(404, "VARIANT_NOT_FOUND", "变体不存在或不属于该实验")
    record = iteration_service.adopt_variant(
        db, actor=current_user, experiment=experiment, variant=variant, reason=payload.reason, request=request
    )
    return InterventionPublic.model_validate(record)


@router.post(
    "/experiments/{experiment_id}/rollback",
    response_model=InterventionPublic,
    summary="回滚已采纳实验（管理员）",
)
def rollback_experiment(
    experiment_id: uuid.UUID,
    payload: RollbackRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> InterventionPublic:
    experiment, _variants = iteration_service.get_experiment(db, experiment_id)
    record = iteration_service.rollback_experiment(
        db, actor=current_user, experiment=experiment, reason=payload.reason, request=request
    )
    return InterventionPublic.model_validate(record)


# --------------------------------------------------------------------------------------
# 人工干预（FR4.4）
# --------------------------------------------------------------------------------------


@router.get("/interventions", response_model=list[InterventionPublic], summary="干预记录（管理员）")
def list_interventions(
    action: str | None = Query(default=None, max_length=32),
    include_reverted: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=500),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[InterventionPublic]:
    rows = intervention_service.list_interventions(
        db, action=action, include_reverted=include_reverted, limit=limit
    )
    return [InterventionPublic.model_validate(item) for item in rows]


@router.post(
    "/interventions/tags",
    response_model=InterventionPublic,
    summary="修正标签（管理员）",
)
def fix_tags(
    payload: TagFixRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> InterventionPublic:
    record = intervention_service.apply_tag_fix(
        db,
        actor=current_user,
        target_type=payload.target_type.value,
        target_id=payload.target_id,
        add_tags=payload.add_tags,
        remove_tags=payload.remove_tags,
        reason=payload.reason,
        request=request,
    )
    return InterventionPublic.model_validate(record)


@router.post(
    "/interventions/reindex",
    response_model=InterventionPublic,
    summary="重建文献索引（管理员）",
)
def rebuild_index(
    payload: ReindexRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> InterventionPublic:
    """重跑分块。分块重建是幂等操作，故该干预标记为不可回滚（如实披露）。"""
    record, _count = intervention_service.rebuild_index(
        db,
        actor=current_user,
        document_id=payload.document_id,
        reason=payload.reason,
        request=request,
    )
    return InterventionPublic.model_validate(record)


@router.post(
    "/interventions/recalibrate",
    response_model=InterventionPublic,
    summary="按反馈再校准评分权重（管理员）",
)
def recalibrate(
    payload: ReasonRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> InterventionPublic:
    """一期「重训模型」的规则侧实现：按反馈区分度重算四维权重并立即生效，可回滚。"""
    record = intervention_service.recalibrate_idea_weights(
        db, actor=current_user, reason=payload.reason, request=request
    )
    return InterventionPublic.model_validate(record)


@router.post(
    "/interventions/export-samples",
    response_model=SampleExportResult,
    summary="导出反馈样本（管理员）",
)
def export_samples(
    payload: ExportSamplesRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SampleExportResult:
    """导出「上下文 + 结论 + 原因」样本，供二期真实微调；不生成任何伪造指标。"""
    record, samples = intervention_service.export_samples(
        db,
        actor=current_user,
        component=payload.component.value if payload.component else None,
        limit=payload.limit,
        request=request,
    )
    return SampleExportResult(
        count=len(samples),
        intervention=InterventionPublic.model_validate(record),
        samples=samples,
    )


@router.post(
    "/interventions/{intervention_id}/revert",
    response_model=InterventionPublic,
    summary="回滚干预（管理员）",
)
def revert_intervention(
    intervention_id: uuid.UUID,
    payload: ReasonRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> InterventionPublic:
    """回滚单条干预（如标签修正、权重再校准）。"""
    target = db.get(Intervention, intervention_id)
    if target is None:
        raise ApiError(404, "INTERVENTION_NOT_FOUND", "干预记录不存在")
    record = intervention_service.revert_intervention(
        db, actor=current_user, intervention=target, reason=payload.reason, request=request
    )
    return InterventionPublic.model_validate(record)
