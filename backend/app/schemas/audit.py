"""审计日志的响应模型。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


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
