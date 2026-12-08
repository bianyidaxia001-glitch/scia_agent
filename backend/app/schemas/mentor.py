"""导师工作台的响应模型。

刻意只放「统计数字 + 记录标题 + 时间」，不放任何正文内容（摘要/正文/参数值）：
导师视图是看进展，不是看学生数据内容；内容访问仍走文献/实验自己的
get_visible 归属判断，mentor 角色不因此获得读取学生正文的能力。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class StudentOverview(BaseModel):
    """导师视图里一个学生一行的统计。

    ## 为什么从 3 个计数扩到 7 个（2026-11-27 · P5-㉖）

    首页对导师要做「多学生切换查看的 8 段流程时间轴」，而 8 段是
    检索→选题→文献处理→IDR→实验→论文→投稿→成果。原来只给了
    文献/选题/实验三个数，后四段无从判断——只能显示成"全是未开始"，
    那比不显示更误导（看起来像学生什么都没做）。

    ## draft_paper_count / pending_submission_count 是「待办」不是「总数」

    时间轴每段要挂一个"还有几件事等人处理"的徽标。这两个字段专供徽标：

    - `draft_paper_count`：`status == drafting`，即"还没定稿"；
    - `pending_submission_count`：未到终态的投稿（submitted / under_review /
      major_revision / minor_revision）。**不含 accepted / rejected**，
      那两个已经结束，不该继续催。

    区别于 `paper_count` / `submission_count`（总数，含已完成）——
    混用会让徽标出现"已完成也算待办"的假提醒。
    """

    id: str
    username: str
    full_name: str | None = None
    email: str
    role: str = Field(description="角色（admin 视角能看到非 member 的被指导者）")
    document_count: int = Field(description="名下文献总数")
    topic_count: int = Field(description="名下选题方案总数（含已放弃）")
    experiment_count: int = Field(description="名下实验记录总数")
    idea_count: int = Field(default=0, description="名下 IDR 总数（9 段第 4 段）")
    review_count: int = Field(default=0, description="名下综述总数（9 段第 6 段，B6-1）")
    paper_count: int = Field(default=0, description="名下论文草稿总数，含已归档")
    submission_count: int = Field(default=0, description="名下投稿记录总数")
    achievement_count: int = Field(default=0, description="名下成果总数")
    draft_paper_count: int = Field(
        default=0, description="待办：状态为 drafting 的论文数（时间轴徽标用）"
    )
    pending_submission_count: int = Field(
        default=0, description="待办：未到终态的投稿数（时间轴徽标用，不含 accepted/rejected）"
    )
    last_activity_at: datetime | None = Field(
        description="最近活动时间：last_login_at 与各类记录 created_at 的最大值"
    )
    last_record_at: datetime | None = Field(
        default=None,
        description=(
            "最近一条产出记录的时间（仅文献/选题/实验，**不含登录**）。"
            "用来区分「天天登录但没留下东西」和「真的没动」——"
            "last_activity_at 把登录算作活动，会让停滞信号偏乐观。"
        ),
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
