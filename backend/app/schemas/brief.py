"""简报的请求 / 响应模型（FR1.4 / FR1.5）。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.brief import BriefPeriod, BriefStatus, DeliveryChannel, DeliveryStatus


class BriefItemPublic(BaseModel):
    """简报条目（覆盖 FR1.4 要求的全部字段）。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    rank: int
    title: str
    authors: list[str]
    venue: str | None
    year: int | None
    doi: str | None
    url: str | None
    source: str
    abstract_snippet: str | None
    relevance_score: float
    recommend_reason: str | None


class BriefPublic(BaseModel):
    """简报概要。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    period: BriefPeriod
    status: BriefStatus
    owner_id: uuid.UUID
    owner_display_name: str | None = None
    is_broadcast: bool
    group_id: uuid.UUID | None
    group_name: str | None = None
    batch_id: uuid.UUID | None
    items_count: int
    top_score: float | None
    generation_ms: int | None
    scheduled_send_at: datetime | None
    reviewed_by: uuid.UUID | None
    reviewed_at: datetime | None
    review_reason: str | None
    sent_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BriefDetail(BriefPublic):
    """简报详情（含条目）。"""

    items: list[BriefItemPublic] = Field(default_factory=list)


class BriefPage(BaseModel):
    """简报分页结果。"""

    total: int
    page: int
    page_size: int
    items: list[BriefPublic]


class GenerateBriefRequest(BaseModel):
    """生成简报。"""

    group_id: uuid.UUID | None = Field(default=None, description="留空则汇总当前可见全部关键词组")
    period: BriefPeriod = Field(default=BriefPeriod.manual)
    lookback_hours: int | None = Field(default=None, ge=1, le=24 * 30)
    max_items: int | None = Field(default=None, ge=1, le=50)
    min_score: float | None = Field(default=None, ge=0, le=1, description="最低相关性得分")


class BriefUpdateRequest(BaseModel):
    """修改简报（仅草稿/待审核状态可改）。"""

    title: str | None = Field(default=None, max_length=256)
    remove_item_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)


class BriefApproveRequest(BaseModel):
    """审核通过。"""

    reason: str | None = Field(default=None, max_length=500)
    scheduled_send_at: datetime | None = Field(
        default=None, description="留空表示立即进入发送队列（下一次扫描即发送）"
    )


class BriefRejectRequest(BaseModel):
    """驳回（原因必填）。"""

    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _strip(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("驳回原因不能为空")
        return value.strip()


class BriefDeliveryPublic(BaseModel):
    """投递记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel: DeliveryChannel
    recipient_id: uuid.UUID | None
    recipient_email: str | None
    status: DeliveryStatus
    error: str | None
    sent_at: datetime | None
    created_at: datetime


class BriefSendResult(BaseModel):
    """发送结果。"""

    brief: BriefPublic
    deliveries: list[BriefDeliveryPublic]
    message: str


class DeliveryStats(BaseModel):
    """投递统计（FR1.4 发送成功率的统计依据）。"""

    by_channel: dict[str, dict[str, int]]
    success: int
    failed: int
    skipped: int
    attempted: int
    success_rate: float | None
    note: str


class SchedulerRunResult(BaseModel):
    """定时任务手动触发结果（运维与验收用，便于不等 Beat 立即验证）。"""

    task: str
    summary: dict[str, Any]
    message: str
