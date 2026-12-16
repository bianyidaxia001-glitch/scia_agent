"""我的操作历史（C2）+ 组会一页纸（P6）。

## 为什么单独一个路由文件，不挂进 `/admin`

`/admin/audit-logs` 是**审查**接口：管理员看所有人的操作，含 IP 与 UA，
按角色限权。这里是**自述**接口：任何登录用户看自己做过什么，不含 IP/UA。

两者的字段与权限都不同，混在一个文件里会让"哪个是审查、哪个是自述"变得模糊 ——
而这个区别一旦模糊，最坏的结果是有人给自述接口加上角色参数，于是普通用户
能查到别人的操作历史。

`/global-search` 也是同样的处理（与 `/search` 分开），这里沿用。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.audit import ActivityItem, ActivityPage
from app.schemas.weekly import WeeklySheet
from app.services import activity as service
from app.services import weekly as weekly_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/me/activity", tags=["我的操作历史（C2）"])


@router.get("", response_model=ActivityPage, summary="我最近做过什么")
def list_my_activity(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=service.MAX_PAGE_SIZE),
    include_noise: bool = Query(
        default=False,
        description="是否包含登录与检索记录。默认排除：登录占 54%，会把真正要看的内容挤掉",
    ),
    viewer: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ActivityPage:
    """只返回当前用户自己的操作记录。

    `actor_id` 是硬条件，**没有 admin 分支** —— 想看所有人的操作走
    `/admin/audit-logs`。两个接口的语义不能重叠，否则"我的"这个词就失真了。
    """
    result = service.list_activity(
        db, viewer=viewer, page=page, page_size=page_size, include_noise=include_noise
    )
    counts = service.counts_by_result(db, viewer=viewer)
    return ActivityPage(
        items=[ActivityItem.model_validate(item) for item in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        not_success=counts["not_success"],
    )


@router.get(
    "/weekly",
    response_model=WeeklySheet,
    summary="组会一页纸：近 N 天的读/记/生成/实验（P6）",
)
def weekly_sheet(
    days: int = Query(default=7, ge=1, le=90, description="时间窗（天）：7 = 本周，30 = 本月"),
    viewer: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WeeklySheet:
    """一屏看明白这段时间做了什么：读了几篇 / 记了几条 / 生成了什么 / 实验进展。

    **纯查询**：不写库、不调模型；只统计当前用户自己的记录。
    文案在 `services/weekly.build_text` 里拼成（`text` 字段可直接复制）。

    注意路由顺序：`/weekly` 是固定路径，不受下面 `/{...}` 型路由影响（本文件没有）。
    """
    return WeeklySheet.model_validate(
        weekly_service.build_weekly(db, user=viewer, days=days)
    )
