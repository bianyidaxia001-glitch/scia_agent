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

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.submission import SubmissionStatus
from app.models.user import User
from app.schemas.submission import (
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
