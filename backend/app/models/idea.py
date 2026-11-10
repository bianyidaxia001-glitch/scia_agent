"""科研 Idea 模型（FR3.1 生成与评分 / FR3.2 分类推送 / FR3.3 收藏评论 / FR4.2 偏好库基础）。

设计要点：
- `Idea` 保存结构化产出（问题/方法/创新点/可行性/资源/风险/相关文献），
  相关文献以 `related_docs` 保存**可分块定位的引用信息**（复用 chunk 锚点，保证可溯源）；
- 评分由 `score_*` 四维度 + `score_total` + `score_reason` 构成，评分口径完全可复核；
  同时保存模型自评分（`score_reason.llm_self_score`，可为空），作为 FR4.3 A/B 对照的基线；
- 可见性按状态：draft 仅创建者与管理员；published 对所有已审核会员可见（推送在此基础上记录匹配结果）。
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


class IdeaStatus(str, Enum):
    """Idea 状态。"""

    draft = "draft"
    published = "published"
    archived = "archived"


class FeedbackChannel(str, Enum):
    """推送通道（与简报投递语义一致）。"""

    inbox = "inbox"
    email = "email"


class Idea(Base):
    """科研 Idea。"""

    __tablename__ = "ideas"
    __table_args__ = (Index("ix_ideas_owner_status", "owner_id", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )

    title: Mapped[str] = mapped_column(String(256), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    problem: Mapped[str | None] = mapped_column(Text, nullable=True)
    method: Mapped[str | None] = mapped_column(Text, nullable=True)
    innovation: Mapped[str | None] = mapped_column(Text, nullable=True)
    feasibility: Mapped[str | None] = mapped_column(Text, nullable=True)
    resources: Mapped[str | None] = mapped_column(Text, nullable=True)
    risks: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 分类与标签（FR3.2 分类推送的依据）
    category: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    tags_text: Mapped[str] = mapped_column(String(1024), nullable=False, default="", index=True)

    # 相关文献（含可溯源片段：document_id / citation_key / char 区间 / snippet）
    related_docs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    # 可解释评分（0—1）
    score_novelty: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    score_feasibility: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    score_impact: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    score_compliance: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    score_total: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    score_reason: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=IdeaStatus.draft.value, index=True
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    generation_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 反馈计数（列表页展示用，随反馈写入维护）
    favorites_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    comments_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rating_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rating_avg: Mapped[float | None] = mapped_column(Float, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Idea {self.title[:30]!r} {self.status}>"


class IdeaFeedback(Base):
    """用户对 Idea 的反馈（FR3.3 收藏/评论 + FR4.1 闭环反馈的输入）。

    每个用户对每个 Idea 只有一条记录，可分别维护收藏、评论与评分。
    """

    __tablename__ = "idea_feedbacks"
    __table_args__ = (
        Index("uq_idea_feedbacks_idea_user", "idea_id", "user_id", unique=True),
        Index("ix_idea_feedbacks_user", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    idea_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ideas.id"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)

    is_favorite: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<IdeaFeedback idea={self.idea_id} user={self.user_id}>"


class IdeaSubscription(Base):
    """Idea 订阅偏好（FR3.2 分类推送依据 / FR4.2 结构化偏好库的一等公民）。"""

    __tablename__ = "idea_subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, unique=True
    )
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    categories: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    tags_text: Mapped[str] = mapped_column(String(1024), nullable=False, default="", index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<IdeaSubscription user={self.user_id}>"


class IdeaPush(Base):
    """Idea 推送记录（FR3.2：按分类/标签匹配订阅者并逐条记录投递结果）。"""

    __tablename__ = "idea_pushes"
    __table_args__ = (Index("ix_idea_pushes_idea", "idea_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    idea_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ideas.id"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)

    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    matched_tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<IdeaPush idea={self.idea_id} user={self.user_id} {self.status}>"
