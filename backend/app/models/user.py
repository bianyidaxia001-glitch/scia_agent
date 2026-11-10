"""用户模型：角色（管理员/会员/访客）与审核状态。

对应需求 FR1.6：邮箱经管理员审核后加入；角色分管理员、会员、访客。
"""

import uuid
from datetime import UTC, datetime
from enum import Enum

from sqlalchemy import DateTime, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


def utcnow() -> datetime:
    """统一使用带时区的 UTC 时间。"""
    return datetime.now(UTC)


class UserRole(str, Enum):
    """系统角色。"""

    admin = "admin"
    member = "member"
    guest = "guest"


class UserStatus(str, Enum):
    """账号审核状态。未审核（pending）的账号不得登录，也不得接收简报。"""

    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    disabled = "disabled"


class User(Base):
    """用户表。

    角色与状态用字符串存储（而非数据库枚举），便于后续扩展角色而不需要改类型。
    """

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)

    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default=UserRole.member.value, index=True
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=UserStatus.pending.value, index=True
    )

    # 审核信息：满足「审核操作留痕」的可追溯要求（完整操作轨迹另见 audit_logs）
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<User {self.email} role={self.role} status={self.status}>"
