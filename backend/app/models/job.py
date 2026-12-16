"""异步任务模型（B2-5，2026-12-04）。

## 为什么要有这张表

生成类功能（综述 / 论文批量 / 研究方案 / 简报 / 讲解稿 / 多智能体）此前都是
**同步 HTTP 请求**：点下按钮、浏览器挂在那儿等 2–13 分钟，中途刷新 = 结果全丢，
超时 = 假失败。这不是体验问题，是**用户会重复点、重复生成、重复烧 token**。

`jobs` 把「发起」与「执行」拆开：POST 立刻返回 202 + job_id，前端轮询状态。
关掉页面再回来仍能看到进度，取消按钮也才有意义。

## 为什么 status 用字符串不用 PG enum

迁移到 PostgreSQL 时 `ALTER TYPE ... ADD VALUE` 在事务里有限制，SQLite 更是
完全不支持枚举。用 `String(20)` + Python 侧 `StrEnum` 常量，两边都省事。
**代价**：数据库层拦不住非法值，只能靠 service 层校验 —— 可接受，因为写入只经过
`jobs.transition()` 一个入口。

## 为什么 cancel 用独立字段而不是直接改 status

`cancel_requested` 是**请求**，`status == cancelled` 是**结果**。两者必须分开：

- 任务正在调用大模型（不可中断的同步调用），点取消时不能立刻把 status 改成
  cancelled —— 那个调用还在跑，跑完会写结果，就会出现「已取消但结果被写入」。
- 正确流程：置 `cancel_requested=True` → 任务在**下一个检查点**看到标记 →
  自己把 status 改成 cancelled 并 return。检查点在「每个阶段之间」，不在调用内部。

## 为什么 progress 用 current/total 两个整数

「3/6」比「50%」信息量大：用户知道还剩 3 个什么。`stage` 给文字（「正在校验引用」），
两者一起构成前端的「综述生成中 3/6 · 正在校验引用 · 已 42 秒」。

## 为什么 result_ref 是字符串不是外键

6 种任务的结果落在 6 张不同的表（reviews / paper_drafts / ideas / briefs / …）。
建 6 个可空外键会得到一张宽而稀疏的表，且每加一种任务就要加一列迁移。
`result_ref` 存结果主键（UUID 字符串），由前端按 `kind` 去对应接口取详情。
**代价**：删结果行不会自动清 job —— 但 job 是历史记录，本来就该留着。
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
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


class JobKind(StrEnum):
    """任务类型。新增一种生成功能就在这里加一个值。"""

    review = "review"
    paper_batch = "paper_batch"
    idea = "idea"
    brief = "brief"
    achievement_script = "achievement_script"
    agent_chain = "agent_chain"
    # P1 文献矩阵（2026-12-16）
    matrix = "matrix"
    # P2 答辩模拟（2026-12-16）
    defense = "defense"


class JobStatus(StrEnum):
    """任务状态。五个值的流转见 `services/jobs.py` 的 `_ALLOWED`。"""

    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


class Job(Base):
    """一次异步生成任务。"""

    __tablename__ = "jobs"
    __table_args__ = (
        # 最常做的查询是「我的某类任务按时间倒序」，两个条件一起走这条索引
        Index("ix_jobs_owner_kind_created", "owner_id", "kind", "created_at"),
        Index("ix_jobs_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    # 可空：老数据与「未归类」任务为 NULL（与 B2-9 的 project_id 口径一致）
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("research_projects.id", ondelete="SET NULL"), nullable=True
    )

    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=JobStatus.queued.value
    )

    # 给用户看的一句话（「生成文献综述：增材制造缺陷监测」），前端浮窗直接显示
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")

    # 进度：stage 是文字阶段，current/total 是「第几个 / 共几个」
    stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    progress_current: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 结果主键（字符串，按 kind 解释）。不用外键，理由见模块 docstring
    result_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 结果的结构化摘要（B2-7，2026-12-04）。**不是结果本身**：正文在 reviews /
    # achievement_scripts / paper_sections 里，这里只放「跑完才知道、前端要显示」
    # 的那几句话。
    #
    # 为什么必须有：论文批量是「单章失败不中断其余」的语义，跑完 5 章成功、
    # 1 章失败是**正常终态**（status=succeeded），失败明细没有别处可放 ——
    # 塞进 error 会把它变成 failed（前端就看不到已完成的那 5 章），
    # 塞进 payload 又违背「payload 是入参快照」（重跑时读它会读到上次的产出）。
    #
    # 约定：每个 handler 自己定义结构，但**只能放可读的摘要**（计数、失败原因），
    # 不放正文。
    result_meta: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 错误码：前端据此决定「重试」还是「去配置模型」
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)

    # 取消：请求与结果分离，理由见模块 docstring
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    # 入参快照：重启后要能重跑 / 排查「当时到底传了什么」
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Job {self.kind} {self.status} {self.progress_current}/{self.progress_total}>"
