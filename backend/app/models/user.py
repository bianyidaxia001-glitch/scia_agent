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
    """系统角色。四级，对应「超管 / 校管 / 导师 / 学生」，另有一个只读的访客。

    | 角色 | 中文 | 能看谁的数据 |
    |---|---|---|
    | `admin` | 超管 | **全部机构**。开发/运维用，演示时不暴露 |
    | `org_admin` | 校管 | **本校全部**（M3 新增）。管本校用户、看本校数据 |
    | `mentor` | 导师 | 本人 + 名下学生（`User.mentor_id`）+ 本校 team/public 文献 |
    | `member` | 学生 | 本人 + 本校 team/public 文献 |
    | `guest` | 访客 | 本人 + public 文献（跨机构也不给） |

    **`admin` 与 `org_admin` 的区别只有一个**：能不能跨机构。其余权限完全一致 ——
    所以代码里凡是判「是不是管理员」的地方要小心：
    `role == admin` 是「超管」，而 `role in (admin, org_admin)` 是「有管理权」。
    这两种判断在本仓库都有，改动时要按语义挑，不能一律替换（见 `permissions.py`）。

    `mentor` 本身也是科研人员，**保留学生端全部菜单**，只是额外多一个
    「查看自己名下学生进展」的能力。谁是谁的学生由 `User.mentor_id` 表达，
    不用单独的组表——一期只有一层「导师 → 学生」，组表是过度设计。
    """

    admin = "admin"
    org_admin = "org_admin"
    mentor = "mentor"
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

    # 所属机构（M3，2026-12-13）。**应用层必填，库里可空** ——
    # 可空只为兼容 SQLite 给已有表加列（`NOT NULL` 要重建整表），迁移里已全量回填。
    #
    # 不用 ForeignKey：与 `mentor_id` 同一条理由（SQLite foreign_keys=OFF，
    # 约束形同虚设），完整性由注册流程与 `test_migrations_data_loss.py` 的断言守住。
    #
    # **隔离靠这一个字段**：没有给 documents 加冗余 org 列，理由见
    # `alembic/versions/20261213_1600_0053_organizations.py` 的 docstring。
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)

    # 导师关系：学生挂在哪个导师名下。自关联外键，NULL 表示还没被任何导师认领。
    # 为什么不建 groups 表：一期只有「导师 → 学生」一层关系，加表是过度设计；
    # 真要多导师多组再迁移升级。
    # 注意不用 ForeignKey：SQLite 默认 foreign_keys=OFF，外键约束形同虚设
    # （项目其他表也是这么处理的），完整性由「指定导师」接口自己校验。
    mentor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<User {self.email} role={self.role} status={self.status}>"
