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


# ---------------------------------------------------------------------------
# 投稿前检查清单（E2）
# ---------------------------------------------------------------------------


class ChecklistItemOut(BaseModel):
    """一项检查。

    `hint` 是「查什么」，不是「注意 XX」。清单要能把模糊焦虑变成可执行动作，
    光有标题的清单只会让人跳过。
    """

    key: str
    label: str
    hint: str
    done: bool = False


class ChecklistUpdateRequest(BaseModel):
    """勾选 / 取消勾选。

    `items` 是**增量**：只传被改动的那几项，服务端合并进已有状态。
    这样两个标签页各勾一项不会互相覆盖。
    """

    items: dict[str, bool] = Field(
        min_length=1,
        description='要改的项，例：{"format": true}。只传改动的项，不是全量覆盖',
    )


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

    # 投稿前检查清单（E2）。条目定义由服务层给出，前端直接渲染，
    # 不在前端再写一遍 6 个 label —— 否则后端加第 7 项时前端看不见。
    checklist_items: list[ChecklistItemOut] = Field(default_factory=list)
    checklist_done: int = Field(default=0, description="已勾选数")
    checklist_total: int = Field(default=0, description="总项数")
    checklist_ready: bool = Field(
        default=False, description="6 项是否全部勾完（是否「可提交」由前端结合状态判断）"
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


# ---------------------------------------------------------------------------
# 审稿意见逐条（B5-34）
# ---------------------------------------------------------------------------


class ReviewCommentPublic(BaseModel):
    """一条审稿意见的对外表示。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    submission_id: uuid.UUID
    no: int
    reviewer: int | None
    comment: str
    response: str | None
    status: str
    #: 解析时的原始编号（`"1."` / `"(2)"` / `"R1-1"`），溯源用
    original_no: str | None
    created_at: datetime
    updated_at: datetime


class ReviewCommentImportRequest(BaseModel):
    """把一段粘贴的文本导入成多条意见。"""

    text: str = Field(
        min_length=1,
        max_length=60000,
        description=(
            "从 PDF / 邮件里复制的审稿意见原文。识别「Reviewer 1:」「1.」「(2)」「R1-1」"
            "这类编号；没有编号时按空行分段"
        ),
    )
    replace: bool = Field(
        default=False,
        description=(
            "true 表示先清空已有意见再导入。已有意见写了回复时会拒绝（409），"
            "避免把已完成的返修工作一起清掉"
        ),
    )


class ReviewCommentImportResult(BaseModel):
    """导入结果。

    `comments` 是**入库后**的全部意见（含追加导入前的旧条目），
    前端直接替换列表即可，不必再查一次。
    """

    imported: int
    comments: list[ReviewCommentPublic]
    summary: dict[str, int]


class ReviewCommentUpdateRequest(BaseModel):
    """修改一条意见。

    **`None` 表示不改这一项**；要把 `response` 清空请传空字符串 `""`
    （见 `services.submission_comments.update_comment` 的说明）。
    """

    comment: str | None = Field(default=None, max_length=4000)
    response: str | None = Field(default=None, max_length=4000)
    status: str | None = Field(default=None, max_length=16)
    no: int | None = Field(default=None, ge=1, le=9999)
    reviewer: int | None = Field(default=None, ge=1, le=99)


class ParsePreviewRequest(BaseModel):
    """只解析不入库（前端「先看切得对不对」）。"""

    text: str = Field(min_length=1, max_length=60000)


class ParsePreviewItem(BaseModel):
    no: int
    reviewer: int | None
    comment: str
    original_no: str


class ParsePreviewResult(BaseModel):
    """解析预览。

    ## 为什么要单独一个预览接口

    「粘 20 条、切错成 3 大块」是常见情况。直接入库再让用户删，
    等于把脏数据先写一遍；而预览让用户**在写库之前**看到切分结果，
    改完再导入。
    """

    count: int
    items: list[ParsePreviewItem]


# ---------------------------------------------------------------------------
# 候选期刊推荐（B5-33）
# ---------------------------------------------------------------------------


class JournalSuggestRequest(BaseModel):
    """按标题 + 摘要查候选期刊。"""

    title: str = Field(min_length=1, max_length=500, description="论文标题")
    abstract: str | None = Field(default=None, max_length=8000, description="摘要，可空")
    keywords: list[str] = Field(default_factory=list, max_length=20)
    #: 也可以直接给论文草稿 id，服务端去取标题与摘要（前端不用重复传）
    paper_draft_id: uuid.UUID | None = None


class JournalCandidateOut(BaseModel):
    name: str
    publisher: str | None = None
    match_count: int
    reasons: list[str] = Field(default_factory=list)
    samples: list[str] = Field(default_factory=list)


class JournalSuggestResult(BaseModel):
    """候选期刊列表。

    ## `disclaimer` 必须随列表一起给

    「不含影响因子 / 分区 / 录用率」这件事必须在**看到列表的位置**说明，
    而不是折叠在某个帮助里 —— 用户看到 5 本刊，第一反应就是
    「哪本好中」，而这份数据回答不了那个问题。
    """

    candidates: list[JournalCandidateOut] = Field(default_factory=list)
    disclaimer: str
    #: 给用户看的提示（如「相关论文太少，候选可能不准」）
    notes: list[str] = Field(default_factory=list)
