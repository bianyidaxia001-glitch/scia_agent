"""投稿台账接口（菜单 #10「投稿状态监测」的降级实现）。

## 必须先说清楚的事

这不是自动监测，是**手动台账**。做不到自动抓取的三条硬理由：
1. 各刊投稿系统不同（Editorial Manager / ScholarOne / 期刊自建），没有统一接口；
2. 查状态必须登录作者账号，程序化登录违反服务条款且会触发风控；
3. 这些系统普遍有反爬与验证码。

因此本模块只提供：录入、状态流转、分组统计、跟进提醒。
`/stats` 返回的 `note` 字段把口径写清楚了，前端应直接显示给用户，
避免演示时被追问「这数字怎么来的」。

## 路由顺序

`/stats` 是静态路径，必须在 `/{record_id}` 之前声明，否则 "stats" 会被当成 UUID 解析。
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Body, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.submission import SubmissionStatus
from app.models.user import User
from app.services import journal_suggest, response_letter, submission_comments
from app.schemas.submission import (
    ChecklistItemOut,
    ChecklistUpdateRequest,
    ParsePreviewItem,
    ParsePreviewResult,
    ReviewCommentImportRequest,
    ReviewCommentImportResult,
    ReviewCommentPublic,
    ReviewCommentUpdateRequest,
    JournalSuggestRequest,
    JournalSuggestResult,
    JournalCandidateOut,
    SubmissionCreateRequest,
    SubmissionPage,
    SubmissionPublic,
    SubmissionStats,
    SubmissionTransitionRequest,
    SubmissionUpdateRequest,
)
from app.services import project_scope
from app.services import submission as submission_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/submissions", tags=["投稿台账（菜单 #10）"])


def _owner_display(db: Session, owner_id: uuid.UUID) -> str | None:
    owner = db.get(User, owner_id)
    if owner is None:
        return None
    return owner.full_name or owner.username


def _to_public(db: Session, record) -> SubmissionPublic:
    data = SubmissionPublic.model_validate(record)
    data.owner_display_name = _owner_display(db, record.owner_id)
    extra = submission_service.decorate(record)
    data.review_days = extra["review_days"]
    data.status_label = extra["status_label"]
    data.is_overdue = extra["is_overdue"]
    data.checklist_items = [
        ChecklistItemOut(**item) for item in extra["checklist_items"]
    ]
    data.checklist_done = extra["checklist_done"]
    data.checklist_total = extra["checklist_total"]
    data.checklist_ready = extra["checklist_ready"]
    return data


@router.get("/stats", response_model=SubmissionStats, summary="投稿统计")
def get_stats(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> SubmissionStats:
    """按状态分组统计数量、平均审稿周期、逾期跟进数。

    样本不足时 `avg_review_days` 返回 null 并在 `note` 里说明原因 ——
    不拿一两条数据算平均值冒充「平均审稿周期」。
    """
    return submission_service.compute_stats(db, user)


@router.get("", response_model=SubmissionPage, summary="投稿记录列表")
def list_submissions(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: SubmissionStatus | None = Query(
        default=None, alias="status", description="按状态筛选"
    ),
    include_archived: bool = Query(default=False, description="是否包含已归档"),
    q: str | None = Query(
        default=None, max_length=200, description="搜论文标题或期刊名"
    ),
    project_id: uuid.UUID | None = Query(
        default=None, description="只看该课题的投稿；不传 = 全部"
    ),
    uncategorized: bool = Query(default=False, description="只看未分类（未归任何课题）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> SubmissionPage:
    # 课题过滤：**必须显式传下去**。第一版只加了接口参数没接线，
    # 表现是「筛选完全没生效」且不报错 —— 正是本项目头号缺陷类型。
    # 这条是 test_project_scope.py 的 400 参数化用例抓出来的。
    pid, only_unc = project_scope.resolve_project_scope(
        project_id=project_id, uncategorized=uncategorized
    )
    records, total = submission_service.list_records(
        db,
        user,
        page=page,
        page_size=page_size,
        status=status_filter,
        include_archived=include_archived,
        keyword=q,
        project_id=pid,
        uncategorized=only_unc,
    )
    return SubmissionPage(
        items=[_to_public(db, r) for r in records],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=SubmissionPublic,
    status_code=status.HTTP_201_CREATED,
    summary="新建投稿记录",
)
def create_submission(
    payload: SubmissionCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> SubmissionPublic:
    record = submission_service.create_record(db, user, payload)
    logger.info("用户 %s 新建投稿记录 %s", user.id, record.id)
    return _to_public(db, record)


@router.get(
    "/{record_id}", response_model=SubmissionPublic, summary="投稿记录详情"
)
def get_submission(
    record_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> SubmissionPublic:
    record = submission_service.get_owned_record(db, record_id, user)
    return _to_public(db, record)


@router.patch(
    "/{record_id}", response_model=SubmissionPublic, summary="修改投稿记录元信息"
)
def update_submission(
    record_id: uuid.UUID,
    payload: SubmissionUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> SubmissionPublic:
    """改标题/期刊/备注/归档等。**状态不从这里改** —— 要走 `/transition` 才能留下历史。"""
    record = submission_service.get_owned_record(db, record_id, user)
    record = submission_service.update_record(db, record, payload)
    return _to_public(db, record)


@router.post(
    "/{record_id}/transition",
    response_model=SubmissionPublic,
    summary="状态流转（写历史）",
)
def transition_submission(
    record_id: uuid.UUID,
    payload: SubmissionTransitionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> SubmissionPublic:
    """把记录推进到新状态，并追加一条历史。

    历史用来算审稿周期（「什么时候从外审变成大修」是台账最有价值的信息）。
    同一状态重复设置不追加历史，避免历史里堆满重复条目。
    """
    record = submission_service.get_owned_record(db, record_id, user)
    record = submission_service.transition_status(
        db,
        record,
        new_status=payload.status,
        status_raw=payload.status_raw,
        note=payload.note,
        decided_at=payload.decided_at,
        next_follow_up_at=payload.next_follow_up_at,
    )
    return _to_public(db, record)


@router.patch(
    "/{record_id}/checklist",
    response_model=SubmissionPublic,
    summary="勾选投稿前检查项（E2）",
)
def update_checklist(
    record_id: uuid.UUID,
    payload: ChecklistUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> SubmissionPublic:
    """勾选 / 取消勾选，返回整条记录（前端直接替换卡片）。

    `items` 是**增量**：只传改动项，服务端合并。两个标签页各勾一项不会互相覆盖。
    未知 key 返回 400 —— 静默忽略会让前端以为勾上了，而库里没存。
    """
    record = submission_service.get_owned_record(db, record_id, user)
    record = submission_service.update_checklist(db, record, payload.items)
    return _to_public(db, record)


@router.delete(
    "/{record_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除投稿记录",
)
def delete_submission(
    record_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    record = submission_service.get_owned_record(db, record_id, user)
    submission_service.delete_record(db, record)
    logger.info("用户 %s 删除投稿记录 %s", user.id, record_id)

# ---------------------------------------------------------------------------
# 审稿意见逐条（B5-34）
# ---------------------------------------------------------------------------


@router.post(
    "/{submission_id}/comments/parse",
    response_model=ParsePreviewResult,
    summary="预览审稿意见的切分结果（不入库）",
)
def parse_review_comments(
    submission_id: uuid.UUID,
    text: str = Body(..., embed=True, min_length=1),
    user: User = Depends(get_current_user),
) -> ParsePreviewResult:
    """只解析、不写库，让用户先看「切得对不对」。

    ## 为什么要有鉴权（2026-12-13 补）

    这个端点原来**没有 `get_current_user`**，是 262 条路由里唯一一条非探针的
    匿名 POST。虽然它只做纯文本切分、不碰库，但仍然不该匿名可用：
    ① 它是**非探针业务端点**，匿名可用会让「哪些接口需要登录」这个边界变糊；
    ② 它消耗服务端 CPU（正则 + 逐条切分），匿名可打等于一个小放大面。

    ## 路径参数 `submission_id` 为什么保留却没用到

    纯解析不需要知道是哪次投稿（`text` 里就是全部输入）。
    保留它是为了让前端调用路径与同组的
    `/{submission_id}/comments`、`/{submission_id}/comments/import` 一致 ——
    同一个界面上的三个请求指向同一个父资源，改路径会让三处不一致。

    **不做归属校验**是刻意的：校验要多查一次库，而这个端点不读该记录的任何字段；
    真正的归属校验在 `import` 那一步（写库时）。

    ## 为什么单独一个接口

    「粘 20 条、切错成 3 大块」很常见。直接入库再让用户删，等于先把脏数据
    写一遍；预览让用户在**写库之前**看到结果，改完再导入。
    """
    items = submission_comments.parse_comments(text)
    return ParsePreviewResult(
        count=len(items),
        items=[
            ParsePreviewItem(
                no=item.no,
                reviewer=item.reviewer,
                comment=item.comment,
                original_no=item.original_no,
            )
            for item in items
        ],
    )


@router.get(
    "/{submission_id}/comments",
    response_model=list[ReviewCommentPublic],
    summary="列出某次投稿的审稿意见",
)
def list_review_comments(
    submission_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ReviewCommentPublic]:
    rows = submission_comments.list_comments(db, user=user, submission_id=submission_id)
    return [ReviewCommentPublic.model_validate(row) for row in rows]


@router.post(
    "/{submission_id}/comments/import",
    response_model=ReviewCommentImportResult,
    status_code=status.HTTP_201_CREATED,
    summary="解析并导入审稿意见",
)
def import_review_comments(
    submission_id: uuid.UUID,
    payload: ReviewCommentImportRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ReviewCommentImportResult:
    """把粘贴的文本切分入库。默认**追加**，`replace=true` 才清空重来。

    `replace` 遇到「已有意见写了回复」时返 409 —— 那会连带清掉已完成的返修工作。
    """
    created = submission_comments.import_comments(
        db,
        user=user,
        submission_id=submission_id,
        text=payload.text,
        replace=payload.replace,
    )
    all_rows = submission_comments.list_comments(
        db, user=user, submission_id=submission_id
    )
    return ReviewCommentImportResult(
        imported=len(created),
        comments=[ReviewCommentPublic.model_validate(row) for row in all_rows],
        summary=submission_comments.summary(all_rows),
    )


@router.patch(
    "/{submission_id}/comments/{comment_id}",
    response_model=ReviewCommentPublic,
    summary="修改一条审稿意见（切错时改）",
)
def update_review_comment(
    submission_id: uuid.UUID,
    comment_id: uuid.UUID,
    payload: ReviewCommentUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ReviewCommentPublic:
    row = submission_comments.update_comment(
        db,
        user=user,
        submission_id=submission_id,
        comment_id=comment_id,
        comment=payload.comment,
        response=payload.response,
        status=payload.status,
        no=payload.no,
        reviewer=payload.reviewer,
    )
    return ReviewCommentPublic.model_validate(row)


@router.delete(
    "/{submission_id}/comments/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除一条审稿意见",
)
def delete_review_comment(
    submission_id: uuid.UUID,
    comment_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    submission_comments.delete_comment(
        db, user=user, submission_id=submission_id, comment_id=comment_id
    )

@router.get(
    "/{submission_id}/response-letter",
    summary="导出回复信（.docx，意见/回复逐条对照）",
)
def export_response_letter(
    submission_id: uuid.UUID,
    include_pending: bool = Query(
        default=True,
        description="false 时只导出已写回复的条目（文件名会标「部分」）",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """生成并下载回复信 docx（B5-35）。

    ## 内容全部来自用户写的回复，不调模型

    返修信里最致命的是编造事实（「已补充 20 组实验」而实际只补了 5 组）。
    模型润色天然倾向把话说满，而审稿人读的就是这些词。
    所以这里只做排版：用户写什么印什么，没写就标「待补充」。

    ## 提示走 header

    与 PPT 导出同一套做法：响应体是 docx 二进制，塞不进 JSON。
    `X-Letter-Hints` 里是 URL 编码的提示（未写回复的条数、不修改但没理由等）。
    """
    from urllib.parse import quote

    content, filename, hints = response_letter.build_docx(
        db, user=user, submission_id=submission_id, include_pending=include_pending
    )

    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
    }
    if hints:
        headers["X-Letter-Hints"] = quote(" | ".join(hints))

    return Response(
        content=content,
        media_type=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
        headers=headers,
    )


@router.get(
    "/{submission_id}/review-progress",
    summary="审稿意见的处理进度（一条话）",
)
def review_comment_summary(
    submission_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """给前端顶部显示「共 6 条，已修改 3，待处理 2」这类摘要。"""
    _record, comments = response_letter.collect(
        db, user=user, submission_id=submission_id
    )
    return {
        "summary": response_letter.summary_line(comments),
        "counts": submission_comments.summary(comments),
    }

@router.post(
    "/journals/suggest",
    response_model=JournalSuggestResult,
    summary="按标题与摘要推荐候选期刊（Crossref，仅供参考）",
)
def suggest_journals(
    payload: JournalSuggestRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> JournalSuggestResult:
    """用「相关论文发表在哪些刊」间接推候选期刊（B5-33）。

    ## 为什么叫「候选」不叫「建议」

    这个方法能回答「同类工作通常发在哪」，**回答不了**「你投哪本更容易中」——
    后者要看影响因子、分区、当前录用率，而这些数据本项目没有授权（R1）。
    文案上区分这两件事，用户才不会把列表当成投稿策略。

    ## 给了 `paper_draft_id` 时自动取标题与摘要

    前端从论文页点进来时只需传 id。让前端重复传标题/摘要的话，
    用户改了草稿标题但没刷新页面，查的就是旧标题 —— 而这种偏差看不出来。
    """
    title = payload.title
    abstract = payload.abstract
    keywords = list(payload.keywords)

    if payload.paper_draft_id is not None:
        from app.models.research import PaperDraft

        draft = db.get(PaperDraft, payload.paper_draft_id)
        if draft is None or (draft.owner_id != user.id and user.role != "admin"):
            raise ApiError(404, "DRAFT_NOT_FOUND", "论文草稿不存在或不属于你")
        title = draft.title or title
        abstract = abstract or getattr(draft, "abstract", None)

    candidates = journal_suggest.suggest(
        title=title, abstract=abstract, keywords=keywords
    )

    notes: list[str] = []
    if len(candidates) < 3:
        notes.append(
            f"只找到 {len(candidates)} 本候选刊，说明 Crossref 上与你这篇主题相近的"
            "期刊论文较少。建议换个说法（或补充英文关键词）再试一次"
        )
    if candidates and candidates[0].match_count <= 1:
        notes.append(
            "排名第一的候选刊也只有 1 篇相近论文，本次结果参考价值有限"
        )

    return JournalSuggestResult(
        candidates=[
            JournalCandidateOut(
                name=item.name,
                publisher=item.publisher,
                match_count=item.match_count,
                reasons=item.reasons,
                samples=item.samples,
            )
            for item in candidates
        ],
        disclaimer=journal_suggest.disclaimer(),
        notes=notes,
    )
