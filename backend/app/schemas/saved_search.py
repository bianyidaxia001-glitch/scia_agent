"""保存的检索（B3-6）的 schema。

## `query` 为什么是强类型而不是 `dict`

存进来的是「筛选条件的可复现最小集」，字段固定就那几个。用 `dict` 会带来两件事：
1. 前端传什么后端就存什么 —— 一个 `{"page": 3}` 混进来，之后每次点开都从第 3 页开始；
2. 拼错字段名（`starredd`）会被静默保存，用户点开发现筛选没生效。

用一个只含白名单字段的模型，拼错直接 422，越界的字段被丢掉。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.document import MAX_YEAR, MIN_YEAR


class SavedSearchQuery(BaseModel):
    """一份筛选条件。**只有这些字段会被保存**。

    刻意不含 `page` / `page_size`：页码不是筛选条件，存了会让
    「点开 → 回到第 3 页」这种怪行为出现。
    """

    model_config = ConfigDict(extra="forbid")

    q: str = Field(default="", max_length=200)
    tag: str = Field(default="", max_length=64)
    starred: bool = False
    year: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    #: 研究方向：UUID 或 "none"（未分类）；空串 = 全部
    project_id: str = Field(default="", max_length=36)
    #: 排序（B3-2）。空串 = 默认顺序。
    #: 这里不枚举校验：非法值在 `document_sort.parse_sort` 里已经被退回默认顺序，
    #: 而保存时把一个旧字段名挡成 422 只会让用户丢了他本来能用的分类
    sort: str = Field(default="", max_length=32)
    order: str = Field(default="asc", max_length=8)


class SavedSearchCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    query: SavedSearchQuery


class SavedSearchUpdate(BaseModel):
    """改名 / 改条件。两个都可选 —— 只改名时不该被迫重传整份条件。"""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    query: SavedSearchQuery | None = None


class SavedSearchPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    query: SavedSearchQuery
    created_at: datetime
    updated_at: datetime


class SavedSearchList(BaseModel):
    items: list[SavedSearchPublic]
