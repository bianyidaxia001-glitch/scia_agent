"""导师给学生的留言 / 待办（菜单 #13 的第二阶段：导师与学生交互）。

## 为什么单独建表，而不是塞进已有的 feedback.py

`models/feedback.py` 是「闭环反馈与迭代学习」（FR4.1—FR4.4）：用户对**系统输出**
打分、写偏好，用来改检索与生成策略。语义是「人 → 系统」。

本表是「导师 → 学生」的人际沟通，收件人是具体的人，还有「已读 / 已办」状态。
两者收件人、生命周期、查询方式都不同，合表会让两边的语义互相污染。

## 为什么不存对话线程

需求是「导师能看到学生进展并给出意见，学生能看到导师意见」——单向留言即可。
做成对话就还要处理谁回复谁、未读计数怎么算、消息顺序，投入产出比不划算。

## 状态只有两档

`pending`（待处理）/ `done`（学生已办）。「已读」用 `read_at` 单独表达：
已读不等于办完，两者混在一个字段里，导师就分不清「学生看了但没做」和「学生还没看」。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import DateTime, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class MentorFeedbackKind(str, Enum):
    """留言类型：指导意见 / 待办事项。"""

    advice = "advice"
    task = "task"


class MentorFeedbackStatus(str, Enum):
    """处理状态：待处理 / 学生已办。"""

    pending = "pending"
    done = "done"


class MentorFeedback(Base):
    """一条导师留言。mentor_id 是写的人，student_id 是收的人。"""

    __tablename__ = "mentor_feedback"
    __table_args__ = (
        # 学生收件箱：按人取、按时间倒序
        Index("ix_mentor_feedback_student_created", "student_id", "created_at"),
        # 导师侧：某个学生名下的历史留言
        Index("ix_mentor_feedback_mentor_created", "mentor_id", "created_at"),
        # 未读 / 未办统计
        Index("ix_mentor_feedback_student_status", "student_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    mentor_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    student_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)

    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default=MentorFeedbackKind.advice.value
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=MentorFeedbackStatus.pending.value
    )

    # 学生第一次打开收件箱时写入；未读判定 = read_at is null
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 学生点「标记已办」时写入
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
