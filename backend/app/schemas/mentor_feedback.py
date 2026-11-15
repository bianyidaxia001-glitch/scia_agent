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


class MentorAttachmentPublic(BaseModel):
    """一个附件。`side` 区分是导师发的资料还是学生交的作业。"""

    id: str
    side: str = Field(description="mentor=导师上传，student=学生上传")
    file_name: str
    file_size: int
    content_type: str | None = Field(default=None, description="上传时的 MIME，未知为 null")
    created_at: datetime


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
    # 学生回给导师的话。未回复时为 None（不是空字符串，前端据此区分
    # 「还没回」和「回了个空」——后者在 schema 层就被挡掉了）
    student_reply: str | None = Field(default=None, description="学生对这条留言的回复，未回复为 null")
    replied_at: datetime | None = Field(default=None, description="回复时间，未回复为 null")
    # 附件：导师与学生各可上传多个。默认空列表而不是 None ——
    # 前端直接 v-for 更省事，也不用区分「没有附件」和「没查附件」
    attachments: list[MentorAttachmentPublic] = Field(
        default_factory=list, description="附件列表（导师资料 + 学生作业）"
    )
    created_at: datetime


class MentorFeedbackReply(BaseModel):
    """学生对一条留言的回话。

    `content` 允许传空字符串：那是**撤回回复**的语义（清掉 student_reply 与
    replied_at）。否则学生想删掉自己那句只能求导师，讲不通。
    前端调用时明确区分：传内容 = 回复，传空 = 撤回。
    """

    content: str = Field(max_length=2000, description="回复正文，最长 2000 字；传空表示撤回")

    @field_validator("content")
    @classmethod
    def _strip(cls, value: str) -> str:
        """去首尾空白。不做非空校验——空值是合法的「撤回」语义。"""
        return value.strip()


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
