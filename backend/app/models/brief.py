"""简报模型（FR1.4 生成与内容 / FR1.5 审核与发送）。

状态机（禁止绕过审核）：
    draft → pending_review → approved → sent
                          ↘ rejected → （可重新提交）pending_review

投递记录与简报分离：一次发送可能涉及多个通道与多个收件人，
每条投递单独记录成功/失败与原因，便于统计「发送成功率」与排查。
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


class BriefStatus(str, Enum):
    """简报状态。"""

    draft = "draft"
    pending_review = "pending_review"
    approved = "approved"
    rejected = "rejected"
    sent = "sent"


class BriefPeriod(str, Enum):
    """简报周期。"""

    daily = "daily"
    weekly = "weekly"
    manual = "manual"


class DeliveryChannel(str, Enum):
    """投递通道。"""

    inbox = "inbox"  # 站内（简报在系统内可见）
    email = "email"


class DeliveryStatus(str, Enum):
    """投递结果。"""

    success = "success"
    failed = "failed"
    skipped = "skipped"  # 通道未配置等，不计入成功率分母


class Brief(Base):
    """简报。"""

    __tablename__ = "briefs"
    __table_args__ = (
        Index("ix_briefs_owner_status", "owner_id", "status"),
        Index("ix_briefs_status_schedule", "status", "scheduled_send_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    period: Mapped[str] = mapped_column(String(16), nullable=False, default=BriefPeriod.manual.value)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=BriefStatus.draft.value, index=True
    )

    # 归属：默认发送给创建者本人；is_broadcast 时额外投递给全部已审核会员（仅管理员可置位）
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    is_broadcast: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    group_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("keyword_groups.id"), nullable=True
    )
    # 数据来源：某次检索批次（可追溯简报内容来自哪次检索）
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)

    items_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    top_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    generation_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    scheduled_send_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Brief {self.title[:30]!r} {self.status}>"


class BriefItem(Base):
    """简报条目（FR1.4 要求的字段：标题、作者、来源、摘要、相关性评分、推荐理由、链接）。"""

    __tablename__ = "brief_items"
    __table_args__ = (Index("ix_brief_items_brief_rank", "brief_id", "rank"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    brief_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("briefs.id"), nullable=False)
    hit_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("search_hits.id"), nullable=True
    )

    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    authors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    venue: Mapped[str | None] = mapped_column(String(512), nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    abstract_snippet: Mapped[str | None] = mapped_column(Text, nullable=True)
    relevance_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    recommend_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<BriefItem #{self.rank} {self.title[:30]!r}>"


class BriefDelivery(Base):
    """投递记录（FR1.4 发送成功率的统计依据）。"""

    __tablename__ = "brief_deliveries"
    __table_args__ = (
        Index("ix_brief_deliveries_brief", "brief_id"),
        Index("ix_brief_deliveries_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    brief_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("briefs.id"), nullable=False)

    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    recipient_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    recipient_email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<BriefDelivery {self.channel} {self.status}>"
