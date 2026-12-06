"""全局搜索接口（C1）。

## 为什么单独一个路由文件，不挂进 `/search`

`/search` 那一组的语义是「联网检索的配置与日志」（关键词组、检索源、检索运行记录）。
全局搜索既不联网、也不属于检索配置 —— 它是"在我自己的东西里找一条记录"。
放进 `/search` 会让 `GET /search/global` 读起来像"在检索结果里再搜一遍"。

独立成 `/global-search` 后，两组接口的边界一眼能看出来。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.search import GlobalSearchHit, GlobalSearchResponse
from app.services import global_search as service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/global-search", tags=["全局搜索（C1）"])


@router.get("", response_model=GlobalSearchResponse, summary="跨模块按标题搜索")
def search(
    q: str = Query(default="", max_length=120, description="查询词；少于 2 个字返回空"),
    viewer: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GlobalSearchResponse:
    """在自己的可见范围内按标题搜 9 类实体。

    ## 为什么是 GET

    只读、可缓存、可重试。用户在搜索框里每敲一次都可能发一次请求，
    用 POST 会让重试策略与审计日志按"写操作"对待一次纯查询。

    ## 为什么不做服务端防抖 / 限流

    防抖属于交互层（前端 200ms），放后端会变成"每个部署都得配一次"。
    而这个查询是 9 次 `LIKE ... LIMIT 6`，在演示库 198 篇的量级上是毫秒级
    （实测 3~8ms）。真要防滥用应该加在网关层，不是这里。
    """
    result = service.search(db, viewer=viewer, query=q)
    return GlobalSearchResponse(
        hits=[
            GlobalSearchHit(
                kind=hit.kind,
                id=hit.id,
                title=hit.title,
                subtitle=hit.subtitle,
                updated_at=hit.updated_at,
                status=hit.status,
                route=hit.route,
                tier=hit.tier,
            )
            for hit in result.hits
        ],
        query=result.query,
        truncated=result.truncated,
        kinds=service.kind_labels(),
        min_length=service.MIN_QUERY_LENGTH,
    )
