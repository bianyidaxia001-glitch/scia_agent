"""示例笔记的接口层（G08 样板页）。

## 这一层只做三件事

1. 声明路径、方法、状态码、response_model；
2. 用 `Depends` 拿 db 和当前用户；
3. 调 service，把结果转成 Public schema。

**不要在这里写业务判断**（比如「标题不能重复」）。写在 service 里，
否则换个入口（CLI、定时任务）就没这条规则了。

## 路由顺序仍然要注意

`/{sample_id}` 是通配路径。如果以后要加 `/stats` 这种静态路径，
必须声明在 `/{sample_id}` **之前**，否则 `/stats` 会被当成 sample_id 去解析，
报 UUID 格式错误。现在只有一条静态路径不需要担心，但先记住。

## 状态码

- 列表 / 详情：200
- 新建：201（`status_code=status.HTTP_201_CREATED`）
- 修改：200
- 删除：204，且**不返回 body**（返回 None）
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.demo_sample import (
    DemoSampleCreateRequest,
    DemoSamplePublic,
    DemoSampleUpdateRequest,
)
from app.services import demo_sample as service

router = APIRouter(prefix="/demo-samples", tags=["示例笔记（G08 样板页）"])


@router.get("", response_model=list[DemoSamplePublic], summary="我的笔记列表")
def list_samples(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[DemoSamplePublic]:
    items = service.list_samples(db, user)
    return [DemoSamplePublic.model_validate(item) for item in items]


@router.post(
    "",
    response_model=DemoSamplePublic,
    status_code=status.HTTP_201_CREATED,
    summary="新建笔记",
)
def create_sample(
    payload: DemoSampleCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DemoSamplePublic:
    item = service.create_sample(db, user, payload)
    return DemoSamplePublic.model_validate(item)


@router.get("/{sample_id}", response_model=DemoSamplePublic, summary="笔记详情")
def get_sample(
    sample_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DemoSamplePublic:
    item = service.get_owned(db, sample_id, user)
    return DemoSamplePublic.model_validate(item)


@router.patch("/{sample_id}", response_model=DemoSamplePublic, summary="修改笔记")
def update_sample(
    sample_id: uuid.UUID,
    payload: DemoSampleUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DemoSamplePublic:
    item = service.get_owned(db, sample_id, user)
    item = service.update_sample(db, item, payload)
    return DemoSamplePublic.model_validate(item)


@router.delete(
    "/{sample_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除笔记",
)
def delete_sample(
    sample_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    item = service.get_owned(db, sample_id, user)
    service.delete_sample(db, item)
