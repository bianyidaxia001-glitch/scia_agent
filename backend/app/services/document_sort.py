"""文献列表的排序口径（B3-2）。

## 为什么单开一个模块

排序看着是一行 `order_by`，但有四处会静默出错，而且都在服务端：

1. **没有次级键**：`ORDER BY year` 时同年文献的相对顺序由数据库决定，
   翻页会看到同一篇出现两次 / 有的一篇都不出现（SQLite 与 PG 的稳定排序
   都不保证给同样的顺序）。**必须带 `id` 兜底**。
2. **NULL 排到哪儿**：`year` 可能为空，`venue` 可能为空。SQLite 把 NULL 当最小、
   PG 把 NULL 当最大 —— 同一份代码在两个库上"降序"的首屏完全不同。
   统一成「NULL 永远排最后」，不依赖方言。
3. **字段白名单**：`sort=title; drop table` 这种直接拼进 `order_by` 就是注入。
   只接受枚举里的字段，其它一律忽略而不是报错（前端旧版本传了新字段时
   不该整个列表 500）。
4. **星标置顶**：默认顺序是「星标优先 + 时间」，用户一旦显式排序，
   星标置顶必须让位 —— 否则「按年份降序」里会插着几篇 2015 年的星标文献。
"""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import ColumnElement, nulls_last

from app.models.document import Document


class SortField(StrEnum):
    """可排序字段。**这就是白名单** —— 不在其中的字段不会被拼进 SQL。"""

    created_at = "created_at"
    year = "year"
    title = "title"
    venue = "venue"


class SortOrder(StrEnum):
    asc = "asc"
    desc = "desc"


#: 默认顺序：星标优先，再按入库时间倒序。
#:
#: 这是 B3-2 之前的唯一口径，保留为默认值 —— 用户没点表头时行为完全不变。
DEFAULT_SORT: tuple[tuple[str, str], ...] = (
    ("is_starred", "desc"),
    ("created_at", "desc"),
)


def parse_sort(
    sort: str | None, order: str | None
) -> tuple[SortField, SortOrder] | None:
    """解析 `?sort=&order=`。**非法值返回 None（用默认顺序）而不是抛错**。

    ## 为什么不抛 422

    排序是**展示偏好**，不是业务参数。前端旧版本 / 收藏的 URL / 手改地址栏
    都可能带着一个已废弃的字段名，这时最合理的反应是「按默认顺序给你看」，
    而不是「整个文献库打不开」。真正的注入风险由白名单挡住，与抛不抛错无关。
    """
    if not sort:
        return None
    try:
        field = SortField(sort.lower())
    except ValueError:
        return None
    try:
        order_value = SortOrder((order or "asc").lower())
    except ValueError:
        return None
    return field, order_value


def order_clauses(sort: tuple[SortField, SortOrder] | None) -> list[ColumnElement]:
    """把解析结果翻成 `order_by` 需要的表达式列表。

    ## NULL 一律排最后

    `nulls_last()` 在 SQLite 与 PostgreSQL 上都会生成合法 SQL（SQLite 3.30+
    支持 `NULLS LAST`，更老的会由 SQLAlchemy 编译成等价写法）。
    「升序时没有年份的排最前」读起来像 bug —— 用户点「年份 ↑」的期待是
    「最早的在上面」，而不是「一堆空值在更上面」。

    ## 末尾必须补 `id`

    同年 / 同刊 / 同名（中文期刊确实有）的文献不少。没有唯一键时，
    **翻页会漏行或重复**：数据库可以给任意顺序，而 `LIMIT/OFFSET` 是按那次
    查询的顺序切的。
    """
    if sort is None:
        return [
            getattr(Document, field).desc() if direction == "desc" else getattr(Document, field).asc()
            for field, direction in DEFAULT_SORT
        ]

    field, direction = sort
    column = getattr(Document, field.value)
    primary = column.desc() if direction == SortOrder.desc else column.asc()
    return [nulls_last(primary), Document.id.asc()]
