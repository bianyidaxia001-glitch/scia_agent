"""示例笔记的服务层（G08 样板页）。

## 分层怎么切

`api/v1/demo_sample.py` 只做三件事：解析参数、调这里、返回。
真正的规则全在这一层。好处是换个入口（脚本、定时任务、另一个路由）不用重写规则，
测试也能直接测这一层，不必起 HTTP 服务。

## 越权为什么返回 404 而不是 403

如果别人的笔记返回 403「无权访问」，等于承认「这条记录存在」。
攻击者可以拿一堆 id 试，凭 403 和 404 的差别就能摸清库里有多少条、id 是不是连续的。
统一返回 404，让对方连「存在与否」都判断不出来 —— 这是项目里所有表的一致做法。

## 为什么用 `exclude_unset` 而不是判断 `is not None`

PATCH 语义下 `{"content": null}` 和 `{}` 是两回事：
- 前者表示「把正文清空」——但我们的 schema 里 content 是 `str | None`，传 null 视为不合法；
- 后者表示「什么都不改」。
用 `exclude_unset=True` 能准确区分「字段没出现在请求里」，避免把没传的字段覆盖成 None。
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.demo_sample import DemoSample
from app.models.user import User
from app.schemas.demo_sample import DemoSampleCreateRequest, DemoSampleUpdateRequest

# 错误码用常量，前端按 code 映射成人话，不要靠匹配 message 文本
NOT_FOUND = ("DEMO_SAMPLE_NOT_FOUND", "笔记不存在")


def list_samples(db: Session, user: User) -> list[DemoSample]:
    """当前用户的全部笔记，按创建时间倒序。

    一定要 `.where(DemoSample.owner_id == user.id)`。这是数据隔离的唯一防线，
    少了这一句，所有用户会看到同一个列表。
    """
    stmt = (
        select(DemoSample)
        .where(DemoSample.owner_id == user.id)
        .order_by(DemoSample.created_at.desc())
    )
    return list(db.scalars(stmt))


def get_owned(db: Session, sample_id: uuid.UUID, user: User) -> DemoSample:
    """取一条属于当前用户的笔记。别人的和不存在的一律 404。

    **读**：演示用只读数据，无写路径。
    """
    item = db.get(DemoSample, sample_id)
    if item is None or item.owner_id != user.id:
        raise ApiError(404, *NOT_FOUND)
    return item


def create_sample(
    db: Session, user: User, payload: DemoSampleCreateRequest
) -> DemoSample:
    item = DemoSample(
        # owner_id 来自登录态，不接受前端传参
        owner_id=user.id,
        title=payload.title.strip(),
        content=payload.content,
    )
    db.add(item)
    db.commit()
    db.refresh(item)  # 拿回数据库生成的 created_at / updated_at
    return item


def update_sample(
    db: Session, item: DemoSample, payload: DemoSampleUpdateRequest
) -> DemoSample:
    # exclude_unset：只取请求里真的出现过的字段
    data = payload.model_dump(exclude_unset=True)
    if "title" in data and data["title"] is not None:
        data["title"] = data["title"].strip()
    for key, value in data.items():
        setattr(item, key, value)
    db.commit()
    db.refresh(item)
    return item


def delete_sample(db: Session, item: DemoSample) -> None:
    db.delete(item)
    db.commit()
