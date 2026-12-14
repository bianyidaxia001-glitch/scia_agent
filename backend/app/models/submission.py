"""投稿台账模型（菜单 #10「投稿状态监测」的降级实现）。

## 为什么是「台账」而不是「监测」

需求方的原始需求是「监测投稿状态」。实际不可行，三条硬理由：
1. 各刊投稿系统不同（Editorial Manager / ScholarOne / 期刊自建），没有统一接口；
2. 查状态必须登录作者账号，程序化登录违反各刊服务条款，也会触发风控；
3. 这些系统普遍有反爬，且需要过验证码。

因此降级为「手动录入 + 状态流转 + 分组视图」：用户自己填，系统负责组织与提醒。
这个降级必须在页面上明写（见分工书 B03/C06 的验收标准），否则被追问「怎么监测的」会答不上来。

## 为什么状态用枚举且允许 `other`

`draft → submitted → under_review → major_revision → minor_revision → accepted / rejected`
是期刊主流的流转路径，但不同刊措辞差异很大（"Decision in Process"、"Awaiting Reviewer Scores"）。
固定枚举会让用户无处安放真实状态，所以留 `other` + `status_raw` 存原始措辞。
程序按枚举分组统计，用户看到的仍是自己填的原话——两边都不牺牲。

## 为什么历史单独一张表

「什么时候从 under_review 变成 major_revision」是投稿台账最有价值的信息
（能算出平均审稿周期）。只存当前状态就把这条信息丢了，所以每次流转写一条 `SubmissionEvent`。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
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
from sqlalchemy.types import JSON

from app.db.session import Base
from app.models.user import utcnow


class SubmissionStatus(str, Enum):
    """投稿状态。程序按这个分组，页面显示 `status_raw` 或它的中文标签。"""

    draft = "draft"  # 草稿，还没投
    submitted = "submitted"  # 已提交
    under_review = "under_review"  # 外审中
    major_revision = "major_revision"  # 大修
    minor_revision = "minor_revision"  # 小修
    accepted = "accepted"  # 录用
    rejected = "rejected"  # 拒稿
    withdrawn = "withdrawn"  # 撤稿
    other = "other"  # 期刊特有状态，原话存 status_raw


class SubmissionRecord(Base):
    """一条投稿记录。"""

    __tablename__ = "submission_records"
    __table_args__ = (
        Index("ix_submission_records_owner_created", "owner_id", "created_at"),
        Index("ix_submission_records_owner_status", "owner_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    #: 所属研究方向（可空 = 未分类）。B2-9（2026-12-04）
    #:
    #: 与 `Document.project_id` 同一口径：**数据库层不建约束**（SQLite 加约束
    #: 需重建表，且默认不强制），删方向时由 `project_service.delete_project`
    #: 在应用层置空 —— 写在应用层才能被测试守住，换库行为也一致。
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("research_projects.id"), nullable=True
    )
    # 关联的论文草稿（可空：可能投的是别人写的或已有论文）
    paper_draft_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("paper_drafts.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # 论文标题独立存一份：即使草稿被删，台账里的投稿历史也要留痕
    paper_title: Mapped[str] = mapped_column(String(500), nullable=False)

    venue: Mapped[str] = mapped_column(String(300), nullable=False)  # 期刊/会议名
    venue_type: Mapped[str | None] = mapped_column(String(32), nullable=True)  # 期刊/会议/预印本

    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=SubmissionStatus.draft.value, index=True
    )
    # 期刊系统里的原始状态措辞，例："Decision in Process"
    status_raw: Mapped[str | None] = mapped_column(String(200), nullable=True)

    # 关键时间点：用于计算审稿周期
    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 用户自设的下次跟进提醒
    next_follow_up_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    # 状态流转历史：[{"from": "submitted", "to": "under_review", "at": "2026-11-10T...", "note": ""}]
    # 快照式存 JSON 而非另开一张表：条数少（一次投稿通常 <10 次流转），
    # 且总是整条读取，拆表反而多一次 JOIN。
    status_history: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )

    #: 投稿前检查清单（E2）：`{"format": true, "figures": false, ...}`
    #:
    #: **缺 key = 未勾选**。不预填 6 个 false，是因为新增检查项时
    #: 老记录不能靠迁移补 key —— 缺 key 即未勾的表示法让「加一项」只改后端常量。
    #: 见迁移 `0051` 的 docstring。
    checklist: Mapped[dict[str, bool]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<SubmissionRecord {self.paper_title!r} → {self.venue} [{self.status}]>"


class ReviewCommentStatus(str, Enum):
    """一条审稿意见的处理状态（B5-34）。

    ## 为什么「不改」是一个正式状态

    审稿人可能误解了方法（「你为什么不用 X？」—— 因为 X 不适用于这个体系）。
    这种情况的回复是「感谢指出，我们考虑过 X，因为…所以选择 Y」，
    与「还没做」完全不同。

    用布尔 `done` 会把两者混成一个 —— 而回复信的措辞、以及「还有几条没处理」
    的统计，都依赖这个区分。
    """

    open = "open"  # 待处理
    addressed = "addressed"  # 已修改
    declined = "declined"  # 不修改（有理由）


class SubmissionReviewComment(Base):
    """一条审稿意见（B5-34）。

    见迁移 `0043` 的 docstring：独立成表是为了「逐条回应」，
    不是「存一段意见文本」。
    """

    __tablename__ = "submission_review_comments"
    __table_args__ = (
        Index(
            "ix_submission_review_comments_sub",
            "submission_id",
            "reviewer",
            "no",
        ),
        # 同一次投稿下编号唯一。不同投稿各自从 1 开始，所以约束带 submission_id。
        Index(
            "uq_submission_review_comments_no",
            "submission_id",
            "no",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    submission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("submission_records.id", ondelete="CASCADE"),
        nullable=False,
    )

    #: 审稿系统里的编号（回复信里写「针对第 3 条」指的就是它）
    no: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 审稿人序号（1/2/3）。可空：有些期刊的意见不标审稿人
    reviewer: Mapped[int | None] = mapped_column(Integer, nullable=True)

    comment: Mapped[str] = mapped_column(Text, nullable=False)
    #: 我的回复。空表示还没写
    response: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ReviewCommentStatus.open.value
    )
    #: 解析器识别出的原始编号（`"1."` / `"(2)"` / `"R1-3"`），改 `no` 后仍能溯源
    original_no: Mapped[str | None] = mapped_column(String(32), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<SubmissionReviewComment #{self.no} {self.status}>"
