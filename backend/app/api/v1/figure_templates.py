"""图样式模板接口（D2）。

## 为什么是独立前缀 `/figure-templates` 而不是 `/figures/templates`

`figures.py` 里有 `@router.get("/{figure_id}")`。挂在 `/figures/templates` 时
会因为**注册顺序**决定命中哪一条 —— 后注册的话 `templates` 会被当成一个
UUID 去解析，报 422「不是合法 uuid」，而报错信息完全指向不了真正原因。

这种坑不值得用「注意注册顺序」的注释来防（下一个人加路由时看不到）。
独立前缀之后两者不可能互相匹配，顺序无关。

## 为什么重名覆盖在 service 而不在路由

见 `services/figure_template.create_template` 的注释：用户的意图是「更新这一套」。
路由层只负责解析请求与记审计。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.figure_template import (
    FigureTemplateCreate,
    FigureTemplatePublic,
    FigureTemplateUpdate,
)
from app.services import figure_template
from app.services.audit import record_audit
from app.models.audit import AuditAction

router = APIRouter(prefix="/figure-templates", tags=["图样式模板"])


@router.get(
    "",
    response_model=list[FigureTemplatePublic],
    summary="我的全部图样式模板",
)
def list_templates(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[FigureTemplatePublic]:
    """按最近更新倒序。**不分页**：上限 12 套（`MAX_TEMPLATES`），
    分页会让「套用样式」多一次翻页动作。"""
    rows = figure_template.list_templates(db, user=current_user)
    return [FigureTemplatePublic.from_row(row) for row in rows]


@router.post(
    "",
    response_model=FigureTemplatePublic,
    status_code=status.HTTP_201_CREATED,
    summary="保存一套样式（重名则覆盖）",
)
def create_template(
    payload: FigureTemplateCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FigureTemplatePublic:
    row = figure_template.create_template(
        db,
        user=current_user,
        name=payload.name,
        style=payload.style,
    )
    record_audit(
        db,
        action=AuditAction.figure_template_save,
        actor=current_user,
        target_type="figure_template",
        target_id=row.id,
        detail={"name": row.name},
        request=request,
    )
    return FigureTemplatePublic.from_row(row)


@router.patch(
    "/{template_id}",
    response_model=FigureTemplatePublic,
    summary="改名 / 改样式",
)
def update_template(
    template_id: uuid.UUID,
    payload: FigureTemplateUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FigureTemplatePublic:
    row = figure_template.update_template(
        db,
        user=current_user,
        template_id=template_id,
        name=payload.name,
        style=payload.style,
    )
    return FigureTemplatePublic.from_row(row)


@router.delete(
    "/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除一套样式",
)
def delete_template(
    template_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    figure_template.delete_template(db, user=current_user, template_id=template_id)
