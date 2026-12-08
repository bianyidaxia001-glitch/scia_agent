"""文献范围的公共过滤条件（B3-27，2026-12-08）。

## 为什么要这个模块

「一篇文献在不在范围内」在这个项目里有 5 份独立实现：qa 的 `_scope_conditions`、
rag 的 `search_chunks`、`_select_documents`、`_select_documents_by_topic`，
以及历史遗留的 `_resolve_scope_documents`。

它们不是有人写错 —— 各调用点对「范围」的要求确实略有不同（一个查分块表、
一个查文献表）。但**可见性 / 标签 / 年份**这三条是逐字重复的。而「范围等于什么」
一旦要改，漏掉一处的后果是**静默错**：删掉的文献又出现在检索结果里、
换了可见性规则后某条链路仍按旧规则走。症状都不在出错的函数里，定位成本极高。

## 为什么不在这里加 limit（这条最容易被"优化"掉）

方案表附录 **D0 明确撤回过**「加上限 + `order_by`」的建议，理由是实测数字：
**任意截断会让 Hit@8 从 88% 掉到 0%**。`rag.py` 的原注释写得更直白 ——
「不限数量 —— 先有全量候选才能保证好文献有资格被检索到」。

D1b 当初担心的「tag 命中 3000 篇要串行切块」已被 D0 的批量判定消掉，
剩下的代价只是加载 N 行 `Document`。**不值得为这点开销牺牲召回率。**

所以本模块只**构造条件**，不决定取多少、也不排序。

## 不含什么（都是刻意的）

- **doc_ids**：qa 用 `Document.id.in_`、`search_chunks` 用
  `DocumentChunk.document_id.in_` —— 字段不同，由调用方自己加。
  强行统一会让其中一个多一次无谓的 join 依赖。
- **分块状态**（`~has_chunk.exists()`）：那是「是否需要建块」，不是
  「在不在范围内」。混进来会让「范围内的文献」这个语义变味（qa.py 的原注释）。
- **任何 400 报错**：本模块是纯条件构造器 —— 不查库、不抛业务错。
  非法 UUID 的校验留在 `qa._scope_conditions`，那里才是解析用户输入的地方。
  把校验塞到这里会让纯查询路径（如 `_pending_chunk_documents`）多一层无关依赖。
"""

from __future__ import annotations

import uuid

from app.models.document import Document
from app.models.user import User
from app.services import library
from app.services.metadata.dedup import tag_search_pattern


def scope_conditions(
    user: User,
    *,
    tag: str | None = None,
    year: int | None = None,
    project_id: uuid.UUID | None = None,
) -> list:
    """构造「文献范围」的过滤条件（可见性 + 标签 + 年份 + 课题）。

    返回的列表直接展开进 `.where(*conditions)`。空参数即该项不参与过滤。

    ## 参数口径

    - `tag` 走 `tag_search_pattern`（与文献库列表、自动补全同一套归一化），
      保证「检索时按标签筛」和「列表里按标签筛」命中同一批文献。
    - `year` 用 `is not None` 而不是真值判断：调用方传入的要么是 `int`
      要么是 `None`。**解析字符串（`int(scope["year"])`）与挡空串是调用方的事**
      —— qa 的 scope 存在 JSON 里，可能是 `""`、可能是 `"2024"`，
      那层转换留在 `qa._scope_conditions`，这里只接受已转好的 int。
    - `project_id` 传 `uuid.UUID`，不是 str。理由同上：本模块不做解析。

    ## 顺序

    可见性在前、其余按 tag → year → project 追加。顺序不影响 SQL 结果，
    但固定下来能让 `EXPLAIN QUERY PLAN` 的对比有意义（后续若要优化扫描）。
    """
    conditions = [library.visible_condition(user)]

    if tag:
        conditions.append(Document.tags_text.like(tag_search_pattern(tag)))

    if year is not None:
        conditions.append(Document.year == year)

    if project_id is not None:
        conditions.append(Document.project_id == project_id)

    return conditions
