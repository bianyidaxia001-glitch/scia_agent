"""闭环反馈与迭代学习用例（FR4.1—FR4.4）。

覆盖：统一反馈入口与幂等、偏好库结构化聚合与撤回、覆盖率与统计口径、
迭代日志、A/B 创建校验/稳定分流/可复算评估/采纳落地与回滚、人工干预（标签修正/重建索引/
按反馈再校准权重/样本导出）与回滚、以及接口层鉴权与越权。
"""

import uuid

import pytest
from sqlalchemy import select

from app.core.errors import ApiError
from app.models.audit import AuditLog
from app.models.feedback import (
    ABAssignment,
    ABExperiment,
    ABVariant,
    ExperimentStatus,
    FeedbackItem,
    FeedbackVerdict,
    Intervention,
    InterventionAction,
    IterationLog,
    Preference,
)
from app.models.idea import Idea, IdeaStatus
from app.models.user import User, UserRole
from app.services import feedback as feedback_service
from app.services import ideas as ideas_service
from app.services import intervention as intervention_service
from app.services import iteration as iteration_service
from app.services import overrides
from app.services.metadata.dedup import tags_to_text


# --------------------------------------------------------------------------------------
# 辅助构造
# --------------------------------------------------------------------------------------


def _idea(
    db,
    owner: User,
    *,
    title: str = "基于熔池监测的缺陷抑制方法",
    tags: list[str] | None = None,
    category: str | None = "过程监测",
    scores: tuple[float, float, float, float] = (0.8, 0.7, 0.6, 1.0),
    status: str = IdeaStatus.draft.value,
) -> Idea:
    """直接构造 Idea（避免依赖大模型，聚焦反馈与迭代逻辑）。"""
    idea = Idea(
        owner_id=owner.id,
        title=title,
        summary="概述",
        problem="问题",
        method="方法",
        innovation="创新点",
        feasibility="可行性",
        resources="资源",
        risks="风险",
        category=category,
        tags=tags or [],
        tags_text=tags_to_text(tags or []),
        related_docs=[],
        score_novelty=scores[0],
        score_feasibility=scores[1],
        score_impact=scores[2],
        score_compliance=scores[3],
        score_total=round(sum(scores) / 4, 4),
        score_reason={"weights": [0.3, 0.3, 0.25, 0.15]},
        status=status,
    )
    db.add(idea)
    db.commit()
    db.refresh(idea)
    return idea


def _feedback(
    db,
    *,
    user: User,
    target_type: str,
    target_id: uuid.UUID,
    verdict: str,
    component: str = "prompt",
    reason_tags: list[str] | None = None,
    comment: str | None = None,
) -> FeedbackItem:
    """直接写入反馈行（供评估类用例构造样本，避免逐个走接口）。"""
    item = FeedbackItem(
        user_id=user.id,
        target_type=target_type,
        target_id=target_id,
        target_title="样本目标",
        verdict=verdict,
        reason_tags=reason_tags or [],
        comment=comment,
        context={},
        component=component,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _assignment(db, *, experiment: ABExperiment, variant: ABVariant, user: User) -> ABAssignment:
    row = ABAssignment(experiment_id=experiment.id, variant_id=variant.id, user_id=user.id)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _experiment(
    db,
    owner: User,
    *,
    component: str = "prompt",
    min_improvement: float = 0.10,
    with_override: bool = False,
) -> tuple[ABExperiment, list[ABVariant]]:
    """建一个「实验组 + 对照组」的实验并直接置为 running。"""
    from app.models.user import utcnow

    experiment = ABExperiment(
        name="提示词 v1 vs v2",
        component=component,
        metric="useful_rate",
        min_improvement=min_improvement,
        status=ExperimentStatus.running.value,
        created_by=owner.id,
        started_at=utcnow(),
    )
    db.add(experiment)
    db.flush()

    control_config = {"version": "v1"}
    variant_config: dict = {"version": "v2"}
    if with_override:
        variant_config["override"] = {"key": "idea.weights", "value": [0.4, 0.3, 0.2, 0.1]}

    control = ABVariant(
        experiment_id=experiment.id,
        name="对照组",
        is_control=True,
        weight=1.0,
        config=control_config,
    )
    variant = ABVariant(
        experiment_id=experiment.id,
        name="实验组",
        is_control=False,
        weight=1.0,
        config=variant_config,
    )
    db.add_all([control, variant])
    db.commit()
    db.refresh(experiment)
    db.refresh(control)
    db.refresh(variant)
    return experiment, [control, variant]


# --------------------------------------------------------------------------------------
# FR4.1 / FR4.2 反馈与偏好库
# --------------------------------------------------------------------------------------


def test_submit_feedback_is_idempotent_and_updates_preferences(db, make_user, make_document):
    member = make_user(email="m@example.com", full_name="张三")
    document = make_document(owner=member, tags=["激光", "增材制造"])

    first = feedback_service.submit_feedback(
        db,
        actor=member,
        target_type="document",
        target_id=document.id,
        verdict=FeedbackVerdict.useful.value,
        reason_tags=["方向明确"],
        comment="方法描述具体，可执行",
    )
    assert first.component == "retrieval"  # 文献反馈默认归因到检索组件

    second = feedback_service.submit_feedback(
        db,
        actor=member,
        target_type="document",
        target_id=document.id,
        verdict=FeedbackVerdict.misunderstood.value,
        reason_tags=["理解错误"],
        comment="摘要抽取有偏差",
    )
    assert second.id == first.id

    rows = db.scalars(select(FeedbackItem)).all()
    assert len(rows) == 1  # 幂等：同一用户同一目标只有一条
    assert rows[0].verdict == FeedbackVerdict.misunderstood.value

    # 旧偏好已随反馈修改被撤回：正反馈产生的主题偏好条目被清理
    topic = db.scalar(
        select(Preference).where(
            Preference.user_id == member.id,
            Preference.dimension == "topic",
            Preference.value == "激光",
        )
    )
    assert topic is None

    # 新原因偏好生效
    reason = db.scalar(
        select(Preference).where(
            Preference.user_id == member.id,
            Preference.dimension == "reason",
            Preference.value == "理解错误",
        )
    )
    assert reason is not None and reason.negative_count == 1 and reason.weight == -1.0


def test_submit_feedback_requires_tag_or_comment(db, make_user, make_document):
    member = make_user()
    document = make_document(owner=member)
    with pytest.raises(ApiError) as exc:
        feedback_service.submit_feedback(
            db,
            actor=member,
            target_type="document",
            target_id=document.id,
            verdict=FeedbackVerdict.useful.value,
        )
    assert exc.value.status_code == 422
    assert exc.value.code == "FEEDBACK_EMPTY"


def test_submit_feedback_rejects_invalid_verdict_and_type(db, make_user, make_document):
    member = make_user()
    document = make_document(owner=member)
    with pytest.raises(ApiError) as exc:
        feedback_service.submit_feedback(
            db,
            actor=member,
            target_type="document",
            target_id=document.id,
            verdict="不存在",
            comment="x",
        )
    assert exc.value.code == "INVALID_VERDICT"

    with pytest.raises(ApiError) as exc2:
        feedback_service.submit_feedback(
            db,
            actor=member,
            target_type="unknown",
            target_id=document.id,
            verdict="useful",
            comment="x",
        )
    assert exc2.value.code == "INVALID_TARGET_TYPE"


def test_submit_feedback_denies_invisible_target(db, make_user, make_document):
    owner = make_user(email="o@example.com")
    other = make_user(email="x@example.com")
    document = make_document(owner=owner, visibility="private")

    with pytest.raises(ApiError) as exc:
        feedback_service.submit_feedback(
            db,
            actor=other,
            target_type="document",
            target_id=document.id,
            verdict="useful",
            comment="看不到也要反馈",
        )
    assert exc.value.status_code == 404  # 不泄露存在性


def test_negative_feedback_does_not_create_topic_preference(db, make_user):
    member = make_user()
    idea = _idea(db, member, tags=["激光"], category="工艺优化")

    feedback_service.submit_feedback(
        db,
        actor=member,
        target_type="idea",
        target_id=idea.id,
        verdict=FeedbackVerdict.infeasible.value,
        reason_tags=["缺少数据"],
    )

    topic_rows = db.scalars(
        select(Preference).where(
            Preference.user_id == member.id, Preference.dimension == "topic"
        )
    ).all()
    assert topic_rows == []  # 负反馈不应反向表达「不喜欢该主题」

    reason = db.scalar(
        select(Preference).where(
            Preference.user_id == member.id,
            Preference.dimension == "reason",
            Preference.value == "缺少数据",
        )
    )
    assert reason is not None and reason.weight == -1.0


def test_positive_feedback_records_topic_and_reason_preferences(db, make_user):
    member = make_user()
    idea = _idea(db, member, tags=["激光选区熔化", "熔池监测"], category="过程监测")

    feedback_service.submit_feedback(
        db,
        actor=member,
        target_type="idea",
        target_id=idea.id,
        verdict=FeedbackVerdict.useful.value,
        reason_tags=["创新点清晰"],
        comment="实验设计具体",
    )

    values = {
        (row.dimension, row.value)
        for row in db.scalars(select(Preference).where(Preference.user_id == member.id)).all()
    }
    assert ("topic", "激光选区熔化") in values
    assert ("topic", "熔池监测") in values
    assert ("topic", "过程监测") in values
    assert ("reason", "创新点清晰") in values


def test_preference_weight_accumulates_across_users(db, make_user):
    first = make_user(email="a@example.com")
    second = make_user(email="b@example.com")
    idea_a = _idea(db, first, tags=["激光"])
    idea_b = _idea(db, second, tags=["激光"])

    feedback_service.submit_feedback(
        db, actor=first, target_type="idea", target_id=idea_a.id,
        verdict="useful", reason_tags=["ok"],
    )
    feedback_service.submit_feedback(
        db, actor=second, target_type="idea", target_id=idea_b.id,
        verdict="useful", reason_tags=["ok"],
    )

    row = db.scalar(
        select(Preference).where(
            Preference.user_id == first.id, Preference.dimension == "reason", Preference.value == "ok"
        )
    )
    assert row.positive_count == 1 and row.weight == 1.0

    summary = feedback_service.preference_summary(db, user=first)
    assert summary["total"] >= 2
    assert summary["positive_signals"] >= 2


def test_coverage_and_stats_reflect_stored_feedback(db, make_user):
    member = make_user()
    scored = _idea(db, member)
    _idea(db, member, title="未评价的 Idea")

    feedback_service.submit_feedback(
        db, actor=member, target_type="idea", target_id=scored.id,
        verdict="useful", reason_tags=["方向明确"],
    )

    coverage = feedback_service.coverage(db, target_type="idea")
    assert coverage["targets"] == 2
    assert coverage["with_verdict"] == 1
    assert coverage["coverage_rate"] == 0.5

    stats = feedback_service.feedback_stats(db, component="prompt")
    assert stats["total"] == 1
    assert stats["useful_rate"] == 1.0
    assert stats["structured_rate"] == 1.0


def test_list_feedback_scopes_by_role(db, make_user):
    first = make_user(email="a@example.com")
    second = make_user(email="b@example.com")
    admin = make_user(email="root@example.com", role=UserRole.admin, full_name="管理员")
    idea_a = _idea(db, first)
    idea_b = _idea(db, second)

    feedback_service.submit_feedback(
        db, actor=first, target_type="idea", target_id=idea_a.id, verdict="useful", reason_tags=["a"]
    )
    feedback_service.submit_feedback(
        db, actor=second, target_type="idea", target_id=idea_b.id, verdict="useless", reason_tags=["b"]
    )

    total_mine, rows_mine = feedback_service.list_feedback(db, user=first)
    assert total_mine == 1 and rows_mine[0].user_id == first.id

    total_all, _ = feedback_service.list_feedback(db, user=admin)
    assert total_all == 2


def test_export_training_samples_shape(db, make_user):
    member = make_user()
    idea = _idea(db, member)
    feedback_service.submit_feedback(
        db, actor=member, target_type="idea", target_id=idea.id,
        verdict="useful", reason_tags=["创新点清晰"], comment="可执行",
    )

    samples = feedback_service.export_training_samples(db, component="prompt")
    assert len(samples) == 1
    assert samples[0]["verdict"] == "useful"
    assert samples[0]["component"] == "prompt"
    assert samples[0]["reason_tags"] == ["创新点清晰"]


# --------------------------------------------------------------------------------------
# FR4.3 迭代日志与 A/B
# --------------------------------------------------------------------------------------


def test_record_iteration_writes_log_and_audit(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    entry = iteration_service.record_iteration(
        db,
        actor=admin,
        component="prompt",
        change_summary="将 idea-v1 的 method 约束改为必须给出参数区间",
        version_from="idea-v1",
        version_to="idea-v2",
        evidence={"feedback_samples": 30},
    )
    assert entry.id is not None
    assert iteration_service.list_iterations(db, component="prompt")[0].version_to == "idea-v2"

    actions = {row.action for row in db.scalars(select(AuditLog)).all()}
    assert "iteration.record" in actions


def test_create_experiment_validations(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)

    with pytest.raises(ApiError) as exc:
        iteration_service.create_experiment(
            db, actor=admin, name="只有一个变体", component="prompt",
            variants=[{"name": "A"}],
        )
    assert exc.value.code == "TOO_FEW_VARIANTS"

    with pytest.raises(ApiError) as exc2:
        iteration_service.create_experiment(
            db, actor=admin, name="两个对照组", component="prompt",
            variants=[{"name": "A", "is_control": True}, {"name": "B", "is_control": True}],
        )
    assert exc2.value.code == "TOO_MANY_CONTROLS"

    experiment, variants = iteration_service.create_experiment(
        db, actor=admin, name="未指定对照组", component="prompt",
        variants=[{"name": "A"}, {"name": "B", "config": {"version": "v2"}}],
    )
    assert variants[0].is_control is True  # 未指定时第一个为对照组
    assert experiment.status == ExperimentStatus.draft.value


def test_start_experiment_state_machine(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    experiment, _ = iteration_service.create_experiment(
        db, actor=admin, name="状态机", component="prompt",
        variants=[{"name": "A"}, {"name": "B"}],
    )
    started = iteration_service.start_experiment(db, actor=admin, experiment=experiment)
    assert started.status == ExperimentStatus.running.value
    assert started.started_at is not None

    with pytest.raises(ApiError) as exc:
        iteration_service.start_experiment(db, actor=admin, experiment=experiment)
    assert exc.value.status_code == 409


def test_assign_variant_is_stable_and_covers_all_users(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    experiment, variants = iteration_service.create_experiment(
        db, actor=admin, name="分流", component="prompt",
        variants=[{"name": "A"}, {"name": "B"}],
    )

    users = [make_user(email=f"u{index}@example.com") for index in range(6)]
    assignments = [
        iteration_service.assign_variant(db, experiment=experiment, variants=variants, user=user)
        for user in users
    ]
    # 稳定性：重复调用返回同一条记录
    again = iteration_service.assign_variant(
        db, experiment=experiment, variants=variants, user=users[0]
    )
    assert again.id == assignments[0].id

    # 确定性：不依赖随机数，同一输入必然同一结果
    assert {row.variant_id for row in assignments} <= {item.id for item in variants}
    total = db.scalars(select(ABAssignment)).all()
    assert len(total) == 6


def test_evaluate_without_samples_reports_no_conclusion(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    experiment, _ = _experiment(db, admin)

    evaluation = iteration_service.evaluate_experiment(
        db, actor=admin, experiment=experiment, persist=False
    )
    assert evaluation.adopt_recommended is False
    assert all(item.metric_value is None for item in evaluation.variants)
    assert any("对照组" in note for note in evaluation.notes)
    assert "无法" in evaluation.reason or "不可用" in evaluation.reason


def test_evaluate_recommends_when_improvement_reaches_threshold(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    experiment, variants = _experiment(db, admin)
    control, treatment = variants[0], variants[1]

    control_users = [make_user(email=f"c{index}@example.com") for index in range(2)]
    treatment_users = [make_user(email=f"t{index}@example.com") for index in range(3)]
    for user in control_users:
        _assignment(db, experiment=experiment, variant=control, user=user)
    for user in treatment_users:
        _assignment(db, experiment=experiment, variant=treatment, user=user)

    # 对照组 1/2 = 0.5；实验组 3/3 = 1.0 → 提升 100%
    _feedback(db, user=control_users[0], target_type="idea", target_id=uuid.uuid4(), verdict="useful")
    _feedback(db, user=control_users[1], target_type="idea", target_id=uuid.uuid4(), verdict="useless")
    for user in treatment_users:
        _feedback(db, user=user, target_type="idea", target_id=uuid.uuid4(), verdict="useful")

    evaluation = iteration_service.evaluate_experiment(db, actor=admin, experiment=experiment)
    assert evaluation.adopt_recommended is True
    assert evaluation.recommended_variant_id == treatment.id
    assert evaluation.variants[1].improvement == 1.0
    # 落库可复算
    assert treatment.metric_value == 1.0
    assert control.metric_value == 0.5
    assert experiment.status == ExperimentStatus.completed.value


def test_evaluate_rejects_improvement_below_threshold(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    experiment, variants = _experiment(db, admin)
    control, treatment = variants[0], variants[1]

    control_users = [make_user(email=f"c{index}@example.com") for index in range(2)]
    treatment_users = [make_user(email=f"t{index}@example.com") for index in range(20)]
    for user in control_users:
        _assignment(db, experiment=experiment, variant=control, user=user)
    for user in treatment_users:
        _assignment(db, experiment=experiment, variant=treatment, user=user)

    # 对照组 1/2 = 0.5；实验组 10/20 = 0.5 → 提升 0%
    _feedback(db, user=control_users[0], target_type="idea", target_id=uuid.uuid4(), verdict="useful")
    _feedback(db, user=control_users[1], target_type="idea", target_id=uuid.uuid4(), verdict="useless")
    for index, user in enumerate(treatment_users):
        verdict = "useful" if index < 10 else "useless"
        _feedback(db, user=user, target_type="idea", target_id=uuid.uuid4(), verdict=verdict)

    evaluation = iteration_service.evaluate_experiment(db, actor=admin, experiment=experiment)
    assert evaluation.adopt_recommended is False
    assert evaluation.recommended_variant_id is None
    assert "低于采纳门槛" in evaluation.reason


def test_adopt_variant_applies_override_and_is_revertible(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    experiment, variants = _experiment(db, admin, component="scoring", with_override=True)
    control, treatment = variants[0], variants[1]

    control_users = [make_user(email=f"c{index}@example.com") for index in range(2)]
    treatment_users = [make_user(email=f"t{index}@example.com") for index in range(4)]
    for user in control_users:
        _assignment(db, experiment=experiment, variant=control, user=user)
    for user in treatment_users:
        _assignment(db, experiment=experiment, variant=treatment, user=user)
    _feedback(
        db, user=control_users[0], target_type="idea", target_id=uuid.uuid4(),
        verdict="useful", component="scoring",
    )
    _feedback(
        db, user=control_users[1], target_type="idea", target_id=uuid.uuid4(),
        verdict="useless", component="scoring",
    )
    for user in treatment_users:
        _feedback(
            db, user=user, target_type="idea", target_id=uuid.uuid4(),
            verdict="useful", component="scoring",
        )

    assert overrides.idea_weights(db) is None

    record = iteration_service.adopt_variant(
        db, actor=admin, experiment=experiment, variant=treatment
    )
    assert record.action == InterventionAction.adopt_variant.value
    assert record.reversible is True
    assert experiment.status == ExperimentStatus.adopted.value
    assert experiment.adopted_variant_id == treatment.id

    # 「采纳」真正改变系统行为：评分权重已落地
    assert overrides.idea_weights(db) == [0.4, 0.3, 0.2, 0.1]

    # 迭代日志留证
    log = db.scalars(
        select(IterationLog).where(IterationLog.experiment_id == experiment.id)
    ).all()
    assert len(log) == 1
    assert log[0].version_from == "v1" and log[0].version_to == "v2"
    assert "evaluation" in log[0].evidence

    rolled = iteration_service.rollback_experiment(db, actor=admin, experiment=experiment)
    assert rolled.action == InterventionAction.rollback_variant.value
    assert experiment.status == ExperimentStatus.rolled_back.value
    assert experiment.adopted_variant_id is None
    assert overrides.idea_weights(db) is None  # 无上一值时删除覆盖，退回环境变量默认


def test_adopt_requires_completed_evaluation_and_valid_variant(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    other_admin_experiment, other_variants = _experiment(db, admin)
    experiment, variants = _experiment(db, admin)

    with pytest.raises(ApiError) as exc:
        iteration_service.adopt_variant(
            db, actor=admin, experiment=experiment, variant=other_variants[1]
        )
    assert exc.value.code == "VARIANT_NOT_IN_EXPERIMENT"

    with pytest.raises(ApiError) as exc2:
        iteration_service.rollback_experiment(db, actor=admin, experiment=experiment)
    assert exc2.value.code == "INVALID_EXPERIMENT_STATUS"


def test_experiment_overview_counts(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    experiment, variants = _experiment(db, admin)
    experiment.status = ExperimentStatus.adopted.value
    experiment.adopted_variant_id = variants[1].id
    db.commit()

    overview = iteration_service.experiment_overview(db)
    assert overview["total"] == 1
    assert overview["adopted"] == 1
    assert overview["adoption_rate"] == 1.0


# --------------------------------------------------------------------------------------
# FR4.4 人工干预与回滚
# --------------------------------------------------------------------------------------


def test_override_validation(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)

    with pytest.raises(ApiError) as exc:
        overrides.set_value(db, key="unknown.key", value=1, actor_id=admin.id)
    assert exc.value.code == "OVERRIDE_KEY_NOT_ALLOWED"

    with pytest.raises(ApiError) as exc2:
        overrides.set_value(db, key="idea.weights", value=[0.5, 0.5, 0.5, 0.5], actor_id=admin.id)
    assert exc2.value.code == "INVALID_OVERRIDE_VALUE"

    with pytest.raises(ApiError) as exc3:
        overrides.set_value(db, key="idea.weights", value=[0.4, 0.3, 0.2], actor_id=admin.id)
    assert exc3.value.code == "INVALID_OVERRIDE_VALUE"

    previous, applied = overrides.set_value(
        db, key="idea.weights", value=[0.4, 0.3, 0.2, 0.1], actor_id=admin.id
    )
    assert previous is None and applied == [0.4, 0.3, 0.2, 0.1]


def test_score_idea_uses_runtime_weights(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    overrides.set_value(db, key="idea.weights", value=[0.1, 0.1, 0.1, 0.7], actor_id=admin.id)

    payload = {
        "title": "激光增材制造缺陷抑制",
        "summary": "结合熔池监测抑制缺陷",
        "method": "在 200—400 W 与 600—1200 mm/s 区间开展正交实验并做金相表征",
        "innovation": "把熔池信号用于闭环",
    }
    result = ideas_service.score_idea(
        payload,
        related_docs=[{"citation_key": "K1"}],
        context=[("K1", "熔池监测用于缺陷抑制的相关片段")],
        weights=overrides.idea_weights(db),
    )
    assert result.reason["weights"]["compliance"] == 0.7
    assert "0.7*compliance" in result.reason["total_formula"]


def test_tag_fix_intervention_snapshots_and_reverts(db, make_user, make_document):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    document = make_document(owner=admin, tags=["激光"])

    record = intervention_service.apply_tag_fix(
        db,
        actor=admin,
        target_type="document",
        target_id=document.id,
        add_tags=["增材制造"],
        remove_tags=["激光"],
        reason="标签归一化",
    )
    db.refresh(document)
    assert record.before["tags"] == ["激光"]
    assert record.after["tags"] == ["增材制造"]
    assert document.tags == ["增材制造"]
    assert document.tags_text == tags_to_text(["增材制造"])

    revert = intervention_service.revert_intervention(db, actor=admin, intervention=record)
    db.refresh(document)
    assert document.tags == ["激光"]
    assert db.get(Intervention, record.id).reverted_at is not None
    assert revert.action == InterventionAction.revert.value


def test_tag_fix_requires_tags_and_target_type(db, make_user, make_document):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    document = make_document(owner=admin)

    with pytest.raises(ApiError) as exc:
        intervention_service.apply_tag_fix(
            db, actor=admin, target_type="document", target_id=document.id
        )
    assert exc.value.code == "NOTHING_TO_UPDATE"

    with pytest.raises(ApiError) as exc2:
        intervention_service.apply_tag_fix(
            db, actor=admin, target_type="review", target_id=document.id, add_tags=["x"]
        )
    assert exc2.value.code == "INVALID_TARGET_TYPE"


def test_reindex_intervention_is_not_reversible(db, make_user, make_document):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    document = make_document(owner=admin)

    record, chunks = intervention_service.rebuild_index(
        db, actor=admin, document_id=document.id, reason="抽取失败后重建"
    )
    assert chunks > 0
    assert record.action == InterventionAction.reindex.value
    assert record.reversible is False

    with pytest.raises(ApiError) as exc:
        intervention_service.revert_intervention(db, actor=admin, intervention=record)
    assert exc.value.code == "NOT_REVERSIBLE"


def test_recalibrate_requires_both_polarities(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    only_positive = _idea(db, admin)
    feedback_service.submit_feedback(
        db, actor=admin, target_type="idea", target_id=only_positive.id,
        verdict="useful", reason_tags=["ok"],
    )
    with pytest.raises(ApiError) as exc:
        intervention_service.recalibrate_idea_weights(db, actor=admin)
    assert exc.value.code == "INSUFFICIENT_FEEDBACK"


def test_recalibrate_applies_weights_and_revert_restores(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    good = _idea(db, admin, title="好 Idea", scores=(0.9, 0.5, 0.5, 1.0))
    bad = _idea(db, admin, title="差 Idea", scores=(0.2, 0.9, 0.5, 1.0))
    feedback_service.submit_feedback(
        db, actor=admin, target_type="idea", target_id=good.id,
        verdict="useful", reason_tags=["ok"],
    )
    feedback_service.submit_feedback(
        db, actor=admin, target_type="idea", target_id=bad.id,
        verdict="useless", reason_tags=["差"],
    )

    record = intervention_service.recalibrate_idea_weights(db, actor=admin)
    weights = overrides.idea_weights(db)
    assert weights is not None
    assert abs(sum(weights) - 1.0) < 1e-6
    # 新颖性在正负样本间区分度最大（0.9 vs 0.2），应获得最高权重
    assert weights[0] == max(weights)
    assert record.after["weights"] == weights
    assert record.reversible is True

    logs = iteration_service.list_iterations(db, component="scoring")
    assert logs and logs[0].version_to == str(weights)

    intervention_service.revert_intervention(db, actor=admin, intervention=record)
    assert overrides.idea_weights(db) is None


def test_export_samples_intervention_records_and_guards_empty(db, make_user):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    with pytest.raises(ApiError) as exc:
        intervention_service.export_samples(db, actor=admin)
    assert exc.value.code == "NO_FEEDBACK_SAMPLES"

    idea = _idea(db, admin)
    feedback_service.submit_feedback(
        db, actor=admin, target_type="idea", target_id=idea.id,
        verdict="useful", reason_tags=["ok"],
    )
    record, samples = intervention_service.export_samples(db, actor=admin, component="prompt")
    assert len(samples) == 1
    assert record.action == InterventionAction.export_samples.value
    assert record.reversible is False


# --------------------------------------------------------------------------------------
# 接口层
# --------------------------------------------------------------------------------------


def test_api_submit_and_list_feedback(client, db, make_user, make_document, bearer):
    member = make_user(email="member@example.com", full_name="李四")
    document = make_document(owner=member)

    response = client.post(
        "/api/v1/feedback",
        json={
            "target_type": "document",
            "target_id": str(document.id),
            "verdict": "useful",
            "reason_tags": ["方向明确"],
            "comment": "摘要准确",
            "context": {"prompt_version": "review-v1", "model": "stub"},
        },
        headers=bearer(member),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["component"] == "retrieval"
    assert body["user_display_name"] == "李四"

    listing = client.get("/api/v1/feedback", headers=bearer(member))
    assert listing.status_code == 200
    assert listing.json()["total"] == 1

    prefs = client.get("/api/v1/preferences", headers=bearer(member))
    assert prefs.status_code == 200
    assert any(item["dimension"] == "reason" for item in prefs.json())

    summary = client.get("/api/v1/preferences/summary", headers=bearer(member))
    assert summary.json()["total"] >= 1


def test_api_feedback_stats_requires_admin(client, db, make_user, make_document, bearer):
    member = make_user(email="member@example.com")
    admin = make_user(email="root@example.com", role=UserRole.admin)
    document = make_document(owner=member)
    client.post(
        "/api/v1/feedback",
        json={
            "target_type": "document",
            "target_id": str(document.id),
            "verdict": "useful",
            "reason_tags": ["ok"],
        },
        headers=bearer(member),
    )

    denied = client.get("/api/v1/feedback/stats", headers=bearer(member))
    assert denied.status_code == 403
    assert denied.json()["code"] == "PERMISSION_DENIED"

    allowed = client.get("/api/v1/feedback/stats", headers=bearer(admin))
    assert allowed.status_code == 200
    assert allowed.json()["structured_rate"] == 1.0

    coverage = client.get(
        "/api/v1/feedback/coverage", params={"target_type": "document"}, headers=bearer(admin)
    )
    assert coverage.status_code == 200
    assert coverage.json()["with_verdict"] == 1


def test_api_iterations_readable_by_member_writable_by_admin(client, make_user, bearer):
    member = make_user(email="member@example.com")
    admin = make_user(email="root@example.com", role=UserRole.admin)

    denied = client.post(
        "/api/v1/iterations",
        json={"component": "prompt", "change_summary": "会员不得写迭代日志"},
        headers=bearer(member),
    )
    assert denied.status_code == 403

    created = client.post(
        "/api/v1/iterations",
        json={
            "component": "retrieval",
            "change_summary": "检索加入主题词加权",
            "version_from": "keyword",
            "version_to": "keyword+topic_boost",
        },
        headers=bearer(admin),
    )
    assert created.status_code == 201

    listing = client.get("/api/v1/iterations", headers=bearer(member))
    assert listing.status_code == 200
    assert listing.json()[0]["component"] == "retrieval"


def test_api_experiment_lifecycle(client, db, make_user, bearer):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    member = make_user(email="member@example.com")

    denied = client.post(
        "/api/v1/experiments",
        json={"name": "越权建实验", "component": "prompt", "variants": [{"name": "A"}, {"name": "B"}]},
        headers=bearer(member),
    )
    assert denied.status_code == 403

    created = client.post(
        "/api/v1/experiments",
        json={
            "name": "提示词 v1 vs v2",
            "component": "prompt",
            "variants": [
                {"name": "对照组", "is_control": True, "config": {"version": "v1"}},
                {"name": "实验组", "config": {"version": "v2"}},
            ],
            "min_improvement": 0.1,
        },
        headers=bearer(admin),
    )
    assert created.status_code == 201, created.text
    experiment = created.json()
    experiment_id = experiment["id"]
    assert experiment["status"] == "draft"
    assert len(experiment["variants"]) == 2

    started = client.post(f"/api/v1/experiments/{experiment_id}/start", headers=bearer(admin))
    assert started.status_code == 200
    assert started.json()["status"] == "running"

    assignment = client.post(
        f"/api/v1/experiments/{experiment_id}/assign", headers=bearer(member)
    )
    assert assignment.status_code == 200
    first_variant = assignment.json()["variant_id"]
    again = client.post(f"/api/v1/experiments/{experiment_id}/assign", headers=bearer(member))
    assert again.json()["variant_id"] == first_variant  # 稳定分流

    evaluated = client.post(
        f"/api/v1/experiments/{experiment_id}/evaluate", headers=bearer(admin)
    )
    assert evaluated.status_code == 200
    assert evaluated.json()["adopt_recommended"] is False

    overview = client.get("/api/v1/experiments/overview", headers=bearer(admin))
    assert overview.json()["total"] == 1


def test_experiment_overview_requires_admin(client, make_user, bearer):
    """实验总览是管理端聚合口径，学生/导师不该拿到（P4-㉕）。

    这条之前缺失：端点早就挂了 `require_admin`，但只有 admin 返回 200 的断言，
    没有"非管理员会被拒"的断言 —— 万一哪天有人把依赖去掉，测试不会红。
    另外两个同类端点（`/domain/plans/stats`、`/domain/graph/merges`）
    的 403 断言分别在 test_domain.py / test_domain_graph.py。
    """
    admin = make_user(email="overview-admin@example.com", role=UserRole.admin)
    member = make_user(email="overview-member@example.com", role=UserRole.member)
    mentor = make_user(email="overview-mentor@example.com", role=UserRole.mentor)

    assert client.get("/api/v1/experiments/overview", headers=bearer(admin)).status_code == 200
    assert client.get("/api/v1/experiments/overview", headers=bearer(member)).status_code == 403
    # 导师也不行：代码用的是 require_admin（比计划表的 admin+mentor 更严），
    # 前端 DomainPlansTab / DomainGraphTab 对非管理员是"不渲染"而非"渲染后报错"。
    assert client.get("/api/v1/experiments/overview", headers=bearer(mentor)).status_code == 403


def test_api_adopt_and_rollback_experiment(client, db, make_user, bearer):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    experiment, variants = _experiment(db, admin, component="scoring", with_override=True)
    control, treatment = variants[0], variants[1]

    control_users = [make_user(email=f"c{index}@example.com") for index in range(2)]
    treatment_users = [make_user(email=f"t{index}@example.com") for index in range(4)]
    for user in control_users:
        _assignment(db, experiment=experiment, variant=control, user=user)
    for user in treatment_users:
        _assignment(db, experiment=experiment, variant=treatment, user=user)
    _feedback(
        db, user=control_users[0], target_type="idea", target_id=uuid.uuid4(),
        verdict="useful", component="scoring",
    )
    _feedback(
        db, user=control_users[1], target_type="idea", target_id=uuid.uuid4(),
        verdict="useless", component="scoring",
    )
    for user in treatment_users:
        _feedback(
            db, user=user, target_type="idea", target_id=uuid.uuid4(),
            verdict="useful", component="scoring",
        )

    adopted = client.post(
        f"/api/v1/experiments/{experiment.id}/adopt",
        json={"variant_id": str(treatment.id), "reason": "提升显著"},
        headers=bearer(admin),
    )
    assert adopted.status_code == 200, adopted.text
    assert overrides.idea_weights(db) == [0.4, 0.3, 0.2, 0.1]

    rolled = client.post(
        f"/api/v1/experiments/{experiment.id}/rollback",
        json={"reason": "线上指标回落"},
        headers=bearer(admin),
    )
    assert rolled.status_code == 200
    assert overrides.idea_weights(db) is None
    # 接口使用独立会话，断言前需让本会话的标识映射失效，避免读到过期对象
    db.expire_all()
    assert db.get(ABExperiment, experiment.id).status == ExperimentStatus.rolled_back.value


def test_api_interventions_endpoints(client, db, make_user, make_document, bearer):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    member = make_user(email="member@example.com")
    document = make_document(owner=admin, tags=["激光"])

    denied = client.post(
        "/api/v1/interventions/tags",
        json={"target_type": "document", "target_id": str(document.id), "add_tags": ["x"]},
        headers=bearer(member),
    )
    assert denied.status_code == 403

    fixed = client.post(
        "/api/v1/interventions/tags",
        json={
            "target_type": "document",
            "target_id": str(document.id),
            "add_tags": ["增材制造"],
            "reason": "标签归一化",
        },
        headers=bearer(admin),
    )
    assert fixed.status_code == 200
    intervention_id = fixed.json()["id"]

    reindexed = client.post(
        "/api/v1/interventions/reindex",
        json={"document_id": str(document.id)},
        headers=bearer(admin),
    )
    assert reindexed.status_code == 200
    assert reindexed.json()["reversible"] is False

    reverted = client.post(
        f"/api/v1/interventions/{intervention_id}/revert",
        json={"reason": "误操作"},
        headers=bearer(admin),
    )
    assert reverted.status_code == 200

    listing = client.get("/api/v1/interventions", headers=bearer(admin))
    assert listing.status_code == 200
    assert len(listing.json()) >= 3


def test_api_recalibrate_and_export_samples(client, db, make_user, bearer):
    admin = make_user(email="root@example.com", role=UserRole.admin)
    good = _idea(db, admin, title="好", scores=(0.9, 0.5, 0.5, 1.0))
    bad = _idea(db, admin, title="差", scores=(0.2, 0.9, 0.5, 1.0))
    feedback_service.submit_feedback(
        db, actor=admin, target_type="idea", target_id=good.id,
        verdict="useful", reason_tags=["ok"],
    )
    feedback_service.submit_feedback(
        db, actor=admin, target_type="idea", target_id=bad.id,
        verdict="useless", reason_tags=["差"],
    )

    recalibrated = client.post(
        "/api/v1/interventions/recalibrate", json={"reason": "首次再校准"}, headers=bearer(admin)
    )
    assert recalibrated.status_code == 200, recalibrated.text
    assert overrides.idea_weights(db) is not None

    exported = client.post(
        "/api/v1/interventions/export-samples",
        json={"component": "prompt", "limit": 10},
        headers=bearer(admin),
    )
    assert exported.status_code == 200
    payload = exported.json()
    assert payload["count"] == 2
    assert {item["verdict"] for item in payload["samples"]} == {"useful", "useless"}
