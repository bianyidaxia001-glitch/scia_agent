"""导师留言的请求 / 响应模型。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.mentor_feedback import MentorFeedbackKind, MentorFeedbackStatus


class MentorFeedbackCreate(BaseModel):
    """导师写一条留言。"""

    kind: MentorFeedbackKind = Field(
        default=MentorFeedbackKind.advice, description="advice=指导意见，task=待办事项"
    )
    content: str = Field(min_length=1, max_length=2000, description="留言正文，1~2000 字")

    @field_validator("content")
    @classmethod
    def _strip(cls, value: str) -> str:
        """去掉首尾空白后再判空，避免「只发了一串空格」的留言。"""
        text = value.strip()
        if not text:
            raise ValueError("留言内容不能为空")
        return text


class MentorFeedbackPublic(BaseModel):
    """一条留言。导师端与学生端共用同一结构，多带两个名字方便前端直接显示。"""

    id: str
    mentor_id: str
    mentor_name: str = Field(description="导师显示名：full_name 优先，退回 username")
    student_id: str
    student_name: str = Field(description="学生显示名：full_name 优先，退回 username")
    kind: str
    content: str
    status: str
    read_at: datetime | None
    done_at: datetime | None
    created_at: datetime


class MentorFeedbackList(BaseModel):
    items: list[MentorFeedbackPublic]
    total: int
    unread: int = Field(default=0, description="其中未读条数（read_at 为空）")
    pending: int = Field(default=0, description="其中未办条数（status=pending）")


class MentorFeedbackUpdate(BaseModel):
    """学生回执：标记已读 / 标记已办。两个字段都可选，至少传一个。"""

    read: bool | None = Field(default=None, description="true=标记已读（写 read_at）")
    status: MentorFeedbackStatus | None = Field(
        default=None, description="done=标记已办，pending=退回未办"
    )
