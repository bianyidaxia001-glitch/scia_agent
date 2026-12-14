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

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, Uuid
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
    """一条导师留言。mentor_id 是写的人，student_id 是收的人。

    ## 为什么有 student_reply（2026-11-15 加）

    需求方 11.13 原话：「之前还要做交互，**导师和学生之间还要做这个沟通**」。
    只有「导师写 → 学生点已办」是单向通知，不是沟通——学生有疑问没法问回去。

    设计上刻意**只给一条回复字段**（不建消息表）：一条留言对应一条回应，
    学生要追问就新起一轮留言（导师再写一条）。这样避免了「会话线程」的复杂度，
    也符合留言是「意见」而不是「聊天记录」的原始定位。

    `replied_at` 与 `student_reply` 同时写；清空回复时两个一起清，
    不留「有时间没内容」的孤儿状态。
    """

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

    # 学生回给导师的话（一条留言最多一条回复，见类文档）
    student_reply: Mapped[str | None] = mapped_column(Text, nullable=True)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class MentorAttachmentSide(str, Enum):
    """附件是谁传的。同一条留言下双方都能传，列表要能分开显示。"""

    mentor = "mentor"
    student = "student"


class MentorFeedbackAttachment(Base):
    """导师留言的附件（2026-11-15 加，11.15 会议议题四）。

    ## 为什么单独成表

    在 `mentor_feedback` 上加 `attachment_key` 之类的字段，一条留言就只能带一个文件。
    学生交作业常常多个文件、导师发资料也一样，所以拆成一对多。

    ## 为什么不复用 `qa_attachments`

    那座表绑 `conversation_id`，语义是「问答会话的附件」。挂到留言上会：
    删会话误删留言附件；权限模型也不一样（问答附件只需会话主人可见，
    留言附件要收发双方都能看）。

    ## `side` 字段的作用

    同一条留言下导师和学生各自可以传文件。列表里必须能区分
    「导师给的资料」和「学生交的作业」——只靠 `uploader_id` 前端还要再查一次用户。
    """

    __tablename__ = "mentor_feedback_attachments"
    __table_args__ = (
        Index("ix_mentor_feedback_attachments_feedback", "feedback_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    feedback_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("mentor_feedback.id", ondelete="CASCADE"), nullable=False
    )
    side: Mapped[str] = mapped_column(String(16), nullable=False)
    uploader_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)

    file_key: Mapped[str] = mapped_column(String(512), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
