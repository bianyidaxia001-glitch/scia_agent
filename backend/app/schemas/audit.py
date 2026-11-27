"""审计日志的响应模型。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AuditLogPublic(BaseModel):
    """审计日志条目。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_id: uuid.UUID | None
    actor_email: str | None
    action: str
    result: str
    target_type: str | None
    target_id: str | None
    reason: str | None
    ip_address: str | None
    detail: dict[str, Any] | None
    created_at: datetime


class AuditLogPage(BaseModel):
    """审计日志分页结果。"""

    total: int
    page: int
    page_size: int
    items: list[AuditLogPublic]


class ActivityItem(BaseModel):
    """一条「我做过什么」。

    字段刻意与 `AuditLogPublic` 分开：那是给管理员看审计用的（含 IP、UA），
    这是给用户自己回看用的（不含 IP/UA —— 用户不需要在这里看到自己的 IP，
    而且面板可能被截图发出去）。
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    action: str = Field(description="原始动作码；前端 `AUDIT_ACTION_LABELS` 负责中文")
    result: str = Field(description="success / failure / denied")
    target_type: str | None = None
    target_id: str | None = None
    reason: str | None = Field(
        default=None, description="失败/被拒的原因；成功时通常为空"
    )
    detail: dict[str, Any] | None = None
    created_at: datetime


class ActivityPage(BaseModel):
    items: list[ActivityItem]
    total: int
    page: int
    page_size: int
    not_success: int = Field(
        default=0, description="其中失败或被拒的条数（口径与列表一致，只算非噪音）"
    )
