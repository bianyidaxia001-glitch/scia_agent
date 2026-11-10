"""闭环反馈与迭代学习模型（FR4.1—FR4.4）。

设计要点：
- **统一反馈入口（FR4.1）**：`FeedbackItem` 覆盖所有产出物（Idea / 综述 / 简报 / 文献 / 检索命中），
  同一用户对同一目标只有一条记录（幂等 upsert），因此「反馈覆盖率 100%」可被逐目标核验；
  每条反馈记录当时生效的 `context`（提示词版本 / 模型 / 检索模式），这是 FR4.3 归因与 A/B 的前提。
- **结构化偏好库（FR4.2）**：`Preference` 以 (user, dimension, value) 唯一，保存权重与正负计数，
  由反馈的原因标签与自由文本聚合而来——自由文本也不会被丢弃（结构化率 100% 可核验）。
- **迭代有据可查（FR4.3）**：`IterationLog` 记录「改了什么、依据是什么、谁批的」；
  `ABExperiment` / `ABVariant` / `ABAssignment` 提供稳定分流与可复算的实验结论。
- **人工干预可回滚（FR4.4）**：`Intervention` 保存 before/after 快照，`reverted_at` 标记已回滚。
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class FeedbackTargetType(str, Enum):
    """反馈目标类型（FR4.1 覆盖率的分母）。"""

    idea = "idea"
    review = "review"
    brief = "brief"
    document = "document"
    search_hit = "search_hit"


class FeedbackVerdict(str, Enum):
    """反馈结论（需求指定：有用、无用、不可行、理解错误等）。"""

    useful = "useful"
    useless = "useless"
    infeasible = "infeasible"
    misunderstood = "misunderstood"
    outdated = "outdated"
    off_topic = "off_topic"
    other = "other"


class PreferenceDimension(str, Enum):
    """偏好维度（结构化偏好库的键）。"""

    tag = "tag"
    topic = "topic"
    reason = "reason"
    source = "source"
    category = "category"
    method = "method"
    venue = "venue"


class IterationComponent(str, Enum):
    """被迭代的系统组件（FR4.3）。"""

    prompt = "prompt"
    retrieval = "retrieval"
    ranking = "ranking"
    scoring = "scoring"
    briefing = "briefing"


class ExperimentStatus(str, Enum):
    """A/B 实验状态。"""

    draft = "draft"
    running = "running"
    completed = "completed"
    adopted = "adopted"
    rolled_back = "rolled_back"


class InterventionAction(str, Enum):
    """人工干预动作（FR4.4）。"""

    fix_tags = "fix_tags"
    reindex = "reindex"
    recalibrate = "recalibrate"
    export_samples = "export_samples"
    adopt_variant = "adopt_variant"
    rollback_variant = "rollback_variant"
    revert = "revert"


class FeedbackItem(Base):
    """统一反馈记录（FR4.1 / FR4.2）。"""

    __tablename__ = "feedback_items"
    __table_args__ = (
        Index("uq_feedback_items_target_user", "target_type", "target_id", "user_id", unique=True),
        Index("ix_feedback_items_component", "component"),
        Index("ix_feedback_items_verdict", "verdict"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False, index=True)

    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    target_title: Mapped[str | None] = mapped_column(String(512), nullable=True)

    verdict: Mapped[str] = mapped_column(String(32), nullable=False)
    # 原因标签（结构化，FR4.2）与自由文本（不丢弃）
    reason_tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 产出该目标时的上下文（提示词版本 / 模型 / 检索模式 / 评分），用于 FR4.3 归因
    context: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # 该反馈用于迭代哪个组件（由目标类型与上下文推导，落库便于聚合）
    component: Mapped[str] = mapped_column(String(32), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<FeedbackItem {self.target_type}:{self.target_id} {self.verdict}>"


class Preference(Base):
    """结构化偏好库（FR4.2）。"""

    __tablename__ = "preferences"
    __table_args__ = (
        Index("uq_preferences_user_dim_value", "user_id", "dimension", "value", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False, index=True)

    dimension: Mapped[str] = mapped_column(String(32), nullable=False)
    value: Mapped[str] = mapped_column(String(256), nullable=False)
    # 权重：正反馈累加、负反馈递减，范围 [-1, 1]，供排序与推送偏好使用
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    positive_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    negative_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_reason: Mapped[str | None] = mapped_column(String(512), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Preference {self.dimension}:{self.value}={self.weight:.2f}>"


class IterationLog(Base):
    """迭代日志（FR4.3）：改了什么、依据什么、谁批准。"""

    __tablename__ = "iteration_logs"
    __table_args__ = (Index("ix_iteration_logs_component", "component"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    component: Mapped[str] = mapped_column(String(32), nullable=False)
    version_from: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version_to: Mapped[str | None] = mapped_column(String(64), nullable=True)
    change_summary: Mapped[str] = mapped_column(Text, nullable=False)
    # 依据（反馈统计 / 实验结论 / 人工判断）
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    experiment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ab_experiments.id"), nullable=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<IterationLog {self.component} {self.version_from}->{self.version_to}>"


class ABExperiment(Base):
    """A/B 实验（FR4.3）。"""

    __tablename__ = "ab_experiments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    component: Mapped[str] = mapped_column(String(32), nullable=False)
    # 采用「有用率」口径：verdict=useful 的比例（分母为该变体下的反馈数）
    metric: Mapped[str] = mapped_column(String(64), nullable=False, default="useful_rate")
    # 采纳门槛：相对对照组提升达到该比例才推荐采纳（需求：≥10%）
    min_improvement: Mapped[float] = mapped_column(Float, nullable=False, default=0.10)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ExperimentStatus.draft.value, index=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    adopted_variant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ABExperiment {self.name} {self.status}>"


class ABVariant(Base):
    """A/B 变体（对照组与实验组）。"""

    __tablename__ = "ab_variants"
    __table_args__ = (Index("ix_ab_variants_experiment", "experiment_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    experiment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ab_experiments.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    is_control: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    # 该变体的实际配置（提示词版本 / 检索参数 / 权重）
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # 指标值由 evaluate_experiment 计算后落库，保证结论可复算
    metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ABVariant {self.name} metric={self.metric_value}>"


class ABAssignment(Base):
    """分流记录（同一用户在实验内稳定分到同一变体，保证指标可比）。"""

    __tablename__ = "ab_assignments"
    __table_args__ = (
        Index("uq_ab_assignments_exp_user", "experiment_id", "user_id", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    experiment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ab_experiments.id"), nullable=False
    )
    variant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ab_variants.id"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ABAssignment exp={self.experiment_id} user={self.user_id}>"


class Intervention(Base):
    """人工干预记录（FR4.4）：带前后快照，可回滚。"""

    __tablename__ = "interventions"
    __table_args__ = (Index("ix_interventions_action", "action"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    before: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    after: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    reason: Mapped[str | None] = mapped_column(String(512), nullable=True)
    reversible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Intervention {self.action} {self.target_type}:{self.target_id}>"
