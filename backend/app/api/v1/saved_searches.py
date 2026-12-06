"""保存的检索接口（B3-6）：`/library/saved-searches`。

## 为什么放在 `/library` 下

它保存的是**文献库的筛选条件**，与文献库共用可见范围与权限模型；
放到 `/search` 下会让人以为是检索页（关键词组）那套东西 —— 那是另一回事：
关键词组是「去哪儿搜、搜索式是什么」，这里是「库内怎么筛」。

## 四个接口都不分页

一个人最多存几十个分类（侧栏放不下更多），列表一次返回完。
加分页只会让前端多一层「下一页」的复杂度，而收益是零。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction, AuditResult
from app.models.saved_search import SavedSearch
from app.models.user import User
from app.schemas.saved_search import (
    SavedSearchCreate,
    SavedSearchList,
    SavedSearchPublic,
    SavedSearchUpdate,
)
from app.services.audit import record_audit

router = APIRouter(prefix="/library/saved-searches", tags=["保存的检索（B3-6）"])

#: 一个人最多存多少个分类。
#:
#: 侧栏是 236px 的一列，20 个已经是「要滚才看得完」。再多说明用户在拿它当
#: 搜索历史用 —— 那个需求该由浏览器历史满足，不该由侧栏承担。
MAX_PER_USER = 20


def _to_public(row: SavedSearch) -> SavedSearchPublic:
    return SavedSearchPublic(
        id=row.id,
        name=row.name,
        query=row.query_json,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("", response_model=SavedSearchList, summary="我的全部保存分类")
def list_saved_searches(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SavedSearchList:
    """只返回**自己的**。别人的筛选条件没有任何共享价值，也不该被看见。"""
    rows = db.scalars(
        select(SavedSearch)
        .where(SavedSearch.owner_id == current_user.id)
        .order_by(SavedSearch.created_at.asc())
    ).all()
    return SavedSearchList(items=[_to_public(row) for row in rows])


@router.post(
    "",
    response_model=SavedSearchPublic,
    status_code=status.HTTP_201_CREATED,
    summary="保存当前筛选为一组分类",
)
def create_saved_search(
    payload: SavedSearchCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SavedSearchPublic:
    """保存一组筛选条件。

    ## 重名返回 409，不自动加后缀

    自动改成「金融（2）」会让人以为**保存成功了两次**，而侧栏里突然多出一个
    自己没起过名字的分类。明确报错让用户改名，虽然多一步，但状态始终清楚。
    """
    existing = db.scalar(
        select(SavedSearch).where(
            SavedSearch.owner_id == current_user.id,
            SavedSearch.name == payload.name.strip(),
        )
    )
    if existing is not None:
        raise ApiError(409, "SAVED_SEARCH_NAME_TAKEN", f"已经有一个叫「{payload.name}」的分类了")

    count = db.scalar(
        select(func.count()).select_from(SavedSearch).where(SavedSearch.owner_id == current_user.id)
    )
    if (count or 0) >= MAX_PER_USER:
        raise ApiError(
            422,
            "SAVED_SEARCH_LIMIT",
            f"最多保存 {MAX_PER_USER} 个分类。要新建请先删掉不再用的",
        )

    row = SavedSearch(
        owner_id=current_user.id,
        name=payload.name.strip(),
        query_json=payload.query.model_dump(),
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        # 唯一索引是最后一道闸：并发下两次同名 POST 都会通过上面的查询
        db.rollback()
        raise ApiError(409, "SAVED_SEARCH_NAME_TAKEN", "同名分类已存在") from exc
    db.refresh(row)

    record_audit(
        db,
        action=AuditAction.saved_search_create,
        actor=current_user,
        target_type="saved_search",
        target_id=row.id,
        detail={"name": row.name, "query": row.query_json},
        request=request,
    )
    return _to_public(row)


@router.patch(
    "/{search_id}",
    response_model=SavedSearchPublic,
    summary="改名 / 更新筛选条件",
)
def update_saved_search(
    search_id: uuid.UUID,
    payload: SavedSearchUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SavedSearchPublic:
    """两个字段都可选：只改名时不该被迫重传整份条件。"""
    row = db.get(SavedSearch, search_id)
    # 越权一律视为不存在，不泄露存在性（与全站口径一致）
    if row is None or row.owner_id != current_user.id:
        raise ApiError(404, "SAVED_SEARCH_NOT_FOUND", "分类不存在")

    if payload.name is not None:
        name = payload.name.strip()
        if name != row.name:
            taken = db.scalar(
                select(SavedSearch).where(
                    SavedSearch.owner_id == current_user.id,
                    SavedSearch.name == name,
                    SavedSearch.id != row.id,
                )
            )
            if taken is not None:
                raise ApiError(409, "SAVED_SEARCH_NAME_TAKEN", f"已经有一个叫「{name}」的分类了")
            row.name = name
    if payload.query is not None:
        row.query_json = payload.query.model_dump()

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(409, "SAVED_SEARCH_NAME_TAKEN", "同名分类已存在") from exc
    db.refresh(row)
    return _to_public(row)


@router.delete(
    "/{search_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除分类",
)
def delete_saved_search(
    search_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    row = db.get(SavedSearch, search_id)
    if row is None or row.owner_id != current_user.id:
        raise ApiError(404, "SAVED_SEARCH_NOT_FOUND", "分类不存在")
    name = row.name
    db.delete(row)
    db.commit()
    record_audit(
        db,
        action=AuditAction.saved_search_delete,
        result=AuditResult.success,
        actor=current_user,
        target_type="saved_search",
        target_id=search_id,
        detail={"name": name},
        request=request,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
