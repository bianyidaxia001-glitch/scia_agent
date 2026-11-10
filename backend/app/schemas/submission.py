"""投稿台账（菜单 #10 的降级实现）的请求/响应模型。

## 定位说明

这是**手动台账**，不是自动监测。各刊投稿系统互不相同、需登录作者账号、普遍有反爬，
程序化抓取状态做不到。因此接口只做「录入 / 状态流转 / 分组统计 / 跟进提醒」，
页面上必须明写「状态由用户手动更新」。

## 状态为什么允许 other + status_raw

期刊措辞差异大（"Decision in Process" / "Awaiting Reviewer Scores"），
固定枚举装不下。程序按 `status` 分组统计，用户看到自己填的 `status_raw` 原话。

## 流转历史

`status_history` 是 JSON 数组，每项 `{from, to, at, note}`。
台账最有价值的信息是「什么时候从外审变成大修」这类时间点，能算平均审稿周期。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.submission import SubmissionStatus


class SubmissionCreateRequest(BaseModel):
    """新建投稿记录。"""

    paper_title: str = Field(min_length=1, max_length=500, description="论文标题")
    venue: str = Field(min_length=1, max_length=300, description="期刊或会议名")
    venue_type: str | None = Field(
        default=None, max_length=32, description="期刊 / 会议 / 预印本"
    )
    paper_draft_id: uuid.UUID | None = Field(
        default=None, description="关联的论文草稿 id，可空"
    )
    status: SubmissionStatus = Field(
        default=SubmissionStatus.draft, description="初始状态"
    )
    status_raw: str | None = Field(
        default=None, max_length=200, description="期刊系统里的原始状态措辞"
    )
    submitted_at: datetime | None = Field(default=None, description="投稿时间")
    next_follow_up_at: datetime | None = Field(default=None, description="下次跟进提醒")
    notes: str | None = Field(default=None, max_length=5000)


class SubmissionUpdateRequest(BaseModel):
    """修改投稿记录元信息（不改状态，状态走专门的流转接口）。"""

    paper_title: str | None = Field(default=None, min_length=1, max_length=500)
    venue: str | None = Field(default=None, min_length=1, max_length=300)
    venue_type: str | None = Field(default=None, max_length=32)
    paper_draft_id: uuid.UUID | None = None
    status_raw: str | None = Field(default=None, max_length=200)
    submitted_at: datetime | None = None
    decided_at: datetime | None = None
    next_follow_up_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=5000)
    is_archived: bool | None = None


class SubmissionTransitionRequest(BaseModel):
    """状态流转。每次流转追加一条 history，用于算审稿周期。"""

    status: SubmissionStatus = Field(description="新状态")
    status_raw: str | None = Field(
        default=None, max_length=200, description="期刊原始措辞，状态为 other 时建议填"
    )
    note: str | None = Field(default=None, max_length=1000, description="本次变更备注")
    decided_at: datetime | None = Field(
        default=None, description="录用/拒稿时间；状态为 accepted/rejected 时建议填"
    )
    next_follow_up_at: datetime | None = Field(default=None, description="下次跟进时间")


class SubmissionEventPublic(BaseModel):
    """一条流转历史。"""

    from_status: str | None = Field(default=None, alias="from")
    to_status: str = Field(alias="to")
    at: str
    note: str | None = None

    model_config = ConfigDict(populate_by_name=True)


class SubmissionPublic(BaseModel):
    """一条投稿记录的完整信息。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    owner_display_name: str | None = None
    paper_draft_id: uuid.UUID | None = None
    paper_title: str
    venue: str
    venue_type: str | None = None
    status: SubmissionStatus
    status_raw: str | None = None
    submitted_at: datetime | None = None
    decided_at: datetime | None = None
    next_follow_up_at: datetime | None = None
    status_history: list[dict[str, Any]] = Field(default_factory=list)
    is_archived: bool = False
    notes: str | None = None
    created_at: datetime
    updated_at: datetime

    # 由服务层计算，不落库
    review_days: int | None = Field(
        default=None, description="从投稿到当前（或决定）的天数；未投稿为空"
    )
    status_label: str = Field(default="", description="状态的中文显示名")
    is_overdue: bool = Field(
        default=False, description="是否已过跟进时间仍未更新"
    )


class SubmissionPage(BaseModel):
    """分页结果。"""

    items: list[SubmissionPublic] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


class StatusBucket(BaseModel):
    """分组统计的一格。"""

    status: SubmissionStatus
    label: str
    count: int


class SubmissionStats(BaseModel):
    """投稿统计。

    `avg_review_days` 只在有足够样本时才有意义，样本不足返回 None 并说明原因，
    不拿一两条数据算平均值冒充「平均审稿周期」。
    """

    total: int = 0
    active: int = Field(default=0, description="在审/修改中的数量")
    archived: int = Field(default=0, description="已归档数量")
    by_status: list[StatusBucket] = Field(default_factory=list)
    avg_review_days: float | None = Field(
        default=None, description="平均审稿天数；样本 < 3 时为 None"
    )
    avg_sample_size: int = Field(default=0, description="参与平均值的样本数")
    overdue: int = Field(default=0, description="已过跟进时间未更新的数量")
    note: str = Field(default="", description="口径说明")
