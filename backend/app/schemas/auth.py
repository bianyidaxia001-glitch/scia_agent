"""用户与认证相关的请求 / 响应模型。"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.security import normalize_email, validate_password_strength
from app.models.user import UserRole, UserStatus


class RegisterRequest(BaseModel):
    """注册申请。注册后状态为「待审核」，需管理员通过后才能登录（FR1.6）。"""

    email: EmailStr = Field(description="邮箱，作为登录账号")
    username: str = Field(min_length=3, max_length=32, description="用户名，唯一")
    password: str = Field(min_length=8, max_length=128, description="密码，需含字母与数字")
    full_name: str = Field(min_length=1, max_length=64, description="真实姓名")

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        validate_password_strength(value)
        return value


class LoginRequest(BaseModel):
    """登录请求。"""

    email: EmailStr = Field(description="邮箱")
    password: str = Field(min_length=1, max_length=128, description="密码")

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return normalize_email(value)


class UserPublic(BaseModel):
    """对外暴露的用户信息（绝不含密码哈希）。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    username: str
    full_name: str
    role: UserRole
    status: UserStatus
    created_at: datetime
    last_login_at: datetime | None = None
    # 名下的导师（仅 member 会有值）。管理端要靠它显示「当前导师是谁」，
    # 否则每次分配完都不知道改没改成功。默认 None 保证老响应不受影响。
    mentor_id: uuid.UUID | None = None


class TokenResponse(BaseModel):
    """登录成功响应。"""

    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="令牌有效期（秒）")
    user: UserPublic


class RegisterResponse(BaseModel):
    """注册响应，明确告知需要管理员审核。"""

    user: UserPublic
    message: str = "注册申请已提交，等待管理员审核通过后即可登录"


class ReviewRequest(BaseModel):
    """审核操作请求。"""

    reason: str | None = Field(default=None, max_length=500, description="审核备注/驳回原因")


class ApproveRequest(ReviewRequest):
    """通过审核时可指定角色，默认授予会员。"""

    role: UserRole = Field(default=UserRole.member, description="授予的角色")


class AssignMentorRequest(BaseModel):
    """admin 给 member 指定 / 更换 / 解除导师。

    `mentor_id` 传 `null` 表示解除绑定（学生回到「未认领」状态）；
    传 UUID 表示绑定到该导师。角色变更不在这里做——授角色走审核接口，职责分开。
    """

    mentor_id: uuid.UUID | None = Field(
        default=None,
        description="导师的用户 id；null 表示解除绑定",
    )


class UserPage(BaseModel):
    """用户分页结果。"""

    total: int
    page: int
    page_size: int
    items: list[UserPublic]
