"""课题维度的列表过滤（B2-10，2026-12-04）。

## 为什么要有独立的解析函数，而不是每个接口各写一遍

5 个 list 接口（综述 / 论文 / 实验 / 成果 / 投稿）都要支持同一套过滤语义。
各写一遍必然漂移：某个接口把 `uncategorized` 写成 `uncategorized_only`、
某个忘了互斥校验——而这类不一致只有前端点到那页才发现。

这里只做一件事：**把两个 query 参数解析成一个可判定的三态**。

## 三态语义（**偏离了计划表原文，理由见下**）

| 传参 | 含义 |
|---|---|
| 都不传 | **全部**（不分课题）|
| `project_id=<uuid>` | 只该课题 |
| `uncategorized=true` | 只未分类（`project_id IS NULL`）|
| 两个都给 | 400 —— 语义矛盾，猜一个不如直接报错 |

### 计划表原文是「不传 = 未分类」，为什么没照做

按原文实现会有两个后果，都不是小事：

1. **向后兼容直接断**：现有前端、现有 21 条项目测试、审计脚本、`verify:routes`
   探针全都不传 `project_id`。一旦「不传」变成「只看未分类」，
   用户给产出分完课题后，那些产出在列表里就**消失了** —— 而且不报错。
   这正是本项目反复出现的「静默失效」。

2. **「全部」这个视图没法表达**。用户真的会想「我所有综述」（跨课题扫一遍），
   而三态里必须留一个位置给它。

所以采用「不传 = 全部」。这与 `status` / `kind` 等既有过滤参数的口径一致：
**不传就是不过滤**，这是 REST 列表接口最不意外的默认。

`uncategorized=true` 是显式的，因为它反直觉（「筛选出没有值的」），
做成隐式默认会让人猜不到。
"""

from __future__ import annotations

import uuid
from typing import Any

from app.core.errors import ApiError


def resolve_project_scope(
    *,
    project_id: uuid.UUID | None,
    uncategorized: bool,
) -> tuple[uuid.UUID | None, bool]:
    """解析成 `(project_id, only_uncategorized)`，并做互斥校验。

    单独抽出来是为了**能被单测直接钉**：不用起 HTTP、不用造数据，
    只验「两个都给时抛 400」这一条。
    """
    if project_id is not None and uncategorized:
        raise ApiError(
            400,
            "PROJECT_FILTER_CONFLICT",
            "project_id 与 uncategorized 不能同时使用：前者指定某个课题，后者只看未分类",
        )
    return project_id, uncategorized


def apply_project_filter(
    stmt: Any,
    column: Any,
    *,
    project_id: uuid.UUID | None,
    uncategorized: bool,
) -> Any:
    """给 select 语句加课题过滤。column 是模型上的 `project_id` 列。"""
    pid, only_unc = resolve_project_scope(project_id=project_id, uncategorized=uncategorized)
    if pid is not None:
        return stmt.where(column == pid)
    if only_unc:
        return stmt.where(column.is_(None))
    return stmt
