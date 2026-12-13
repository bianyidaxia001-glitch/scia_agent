"""异步任务的请求 / 响应模型（B2-6）。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.job import JobStatus


class JobPublic(BaseModel):
    """任务状态（前端浮窗与轮询接口共用）。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    status: str
    title: str
    stage: str | None = None
    progress_current: int = 0
    progress_total: int = 0
    result_ref: str | None = None
    #: 结果摘要（B2-7）。结构由各 kind 自己定，统一约定「只放可读摘要」。
    #: 例：paper_batch → {"generated": 5, "failed": [{"section_kind": "results", "reason": "..."}]}
    result_meta: dict[str, Any] | None = None
    error: str | None = None
    error_code: str | None = None
    cancel_requested: bool = False
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime

    # 后端算好「已耗时」，前端不用自己计时（刷新后前端计时器会归零）
    elapsed_seconds: int = 0

    #: 同类任务的**历史中位数**耗时（秒）。样本不足时为 None（前端就不显示估计）。
    #:
    #: 为什么由后端给：不同 kind 差一个数量级（实验方案 0.04s / 选题 17s / 综述 49s），
    #: 前端编一个固定值必然错。而写在前端配置里，改了 kind 的耗时特征就没人同步。
    #: 样本要求与算法见 `services/jobs.typical_seconds`。
    typical_seconds: int | None = None

    @property
    def is_terminal(self) -> bool:
        """终态判定。前端拿到 true 就停轮询。"""
        return self.status in {
            JobStatus.succeeded.value,
            JobStatus.failed.value,
            JobStatus.cancelled.value,
        }


class JobAccepted(BaseModel):
    """202 响应：任务已受理。前端拿 id 去轮询。"""

    job_id: uuid.UUID = Field(description="任务 id，用它轮询 GET /jobs/{id}")
    status: str = Field(default=JobStatus.queued.value, description="初始状态")
    kind: str
    title: str = ""
    message: str = Field(default="任务已受理，正在后台运行", description="给用户看的一句话")


class JobPage(BaseModel):
    """任务列表。"""

    items: list[JobPublic]
    total: int
