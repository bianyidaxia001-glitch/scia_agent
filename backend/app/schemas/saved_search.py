"""保存的检索（B3-6）的 schema。

## `query` 为什么是强类型而不是 `dict`

存进来的是「筛选条件的可复现最小集」，字段固定就那几个。用 `dict` 会带来两件事：
1. 前端传什么后端就存什么 —— 一个 `{"page": 3}` 混进来，之后每次点开都从第 3 页开始；
2. 拼错字段名（`starredd`）会被静默保存，用户点开发现筛选没生效。

用一个只含白名单字段的模型，拼错直接 422（`extra="forbid"`），不会静默存进去。
**注意**：是报错而不是丢弃 —— 丢弃会让前端以为存上了、实际少了一项，
而那种偏差在侧栏里看不出来。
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
    #: 有无全文（C3）。`True` = 有全文，`False` = 仅摘要，`None` = 不筛。
    #:
    #: ## 为什么默认 None 而不是 False
    #:
    #: `False` 是「只看仅摘要的」，是一个**真实的筛选项**，不是空值。
    #: 用 `False` 当默认会让「没筛」和「只要没全文的」混成一件事 ——
    #: 老的保存分类（没有这个 key）会被读成「只看仅摘要」，
    #: 点开一条文献都看不到，且没有任何报错。
    #:
    #: ## 为什么不用三态字符串（"all" / "with" / "without"）
    #:
    #: 前端控件用字符串是因为 `el-select` 把空串当「未选择」；
    #: 那是**界面层**的约束，不该漏进存储格式。接口参数 `has_file` 本来就是
    #: `bool | None`（见 `api/v1/library.py`），这里沿用它，
    #: 两端对同一件事只有一种表示。
    has_file: bool | None = None
    #: 精确年份（旧字段）。**保留是为了兼容已存的数据** ——
    #: 删掉它会让老 `query_json` 里的 `year` 键变成非法字段（`extra="forbid"`），
    #: 整个列表接口 500。新代码用 `year_from`，见下。
    year: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    #: 起始年份（C3）：`>= year_from`。null = 不筛。
    #:
    #: ## 为什么是「≥」而不是精确年
    #:
    #: 真实需求是「只看近几年的」——「2024 及以后」比「正好 2024 年」常用得多。
    #: 精确年做不成这件事：想表达「2024 后」要存一串年份。
    year_from: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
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
