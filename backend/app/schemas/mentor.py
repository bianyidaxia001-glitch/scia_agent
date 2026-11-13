"""导师工作台的响应模型。

刻意只放「统计数字 + 记录标题 + 时间」，不放任何正文内容（摘要/正文/参数值）：
导师视图是看进展，不是看学生数据内容；内容访问仍走文献/实验自己的
get_visible 归属判断，mentor 角色不因此获得读取学生正文的能力。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class StudentOverview(BaseModel):
    """导师视图里一个学生一行的统计。"""

    id: str
    username: str
    full_name: str | None = None
    email: str
    role: str = Field(description="角色（admin 视角能看到非 member 的被指导者）")
    document_count: int = Field(description="名下文献总数")
    topic_count: int = Field(description="名下选题方案总数（含已放弃）")
    experiment_count: int = Field(description="名下实验记录总数")
    last_activity_at: datetime | None = Field(
        description="最近活动时间：last_login_at 与三类记录 created_at 的最大值"
    )


class MentorOverviewResponse(BaseModel):
    students: list[StudentOverview]
    total: int


class RecentItem(BaseModel):
    """一条最近记录，只带标题与时间。documents 没有 status，为 None。"""

    id: str
    title: str
    created_at: datetime
    status: str | None = None


class StudentDetailResponse(BaseModel):
    student: StudentOverview
    recent_documents: list[RecentItem]
    recent_topics: list[RecentItem]
    recent_experiments: list[RecentItem]

    model_config = {
        "json_schema_extra": {
            "example": {
                "student": {
                    "id": "…",
                    "username": "stu01",
                    "email": "stu01@imut.edu.cn",
                    "document_count": 12,
                    "topic_count": 6,
                    "experiment_count": 3,
                    "last_activity_at": "2026-11-13T03:00:00",
                },
                "recent_documents": [{"id": "…", "title": "LPBF 工艺参数…", "created_at": "…"}],
                "recent_topics": [],
                "recent_experiments": [],
            }
        }
    }
