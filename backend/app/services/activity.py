"""我的操作历史（C2 的第二部分）。

## 为什么复用 `audit_logs` 而不是新建一张表

`AuditLog` 已经记了每一次写操作（`document.create` / `document.delete` /
`paper.export` …），共 2242 条，字段齐全（动作、结果、目标、时间、detail）。
再建一张"用户操作历史表"意味着：

- 两处写、两处维护，迟早有一处漏写；
- 同一件事在审计里和在"历史"里说法可能不同；
- 数据会重复膨胀。

所以这个模块只做一件审计接口做不到的事：**按当前用户过滤，并滤掉噪音**。

## 为什么必须滤掉登录

实测演示库 2242 条里 **1205 条是 `auth.login.success`（54%）**。
不滤的话"我的操作历史"第一屏全是登录记录，用户看不到自己删过什么 ——
面板就废了。登录信息在需要时（排查异地登录）另有入口，不在这里。

同理 `rag.search`（581 条）也是噪音：那是**读**操作，且一次问答会产生多轮。
历史面板回答的是「我改过什么」，不是「我搜过什么」。

## 为什么这个接口对 admin 也只返回自己的

`actor_id == viewer.id` 是硬条件，没有 admin 分支。
"我的操作"是**自述**，不是审查 —— 想看所有人的操作走 `/admin/audit-logs`。
如果这里给 admin 放开，两个接口的语义就重叠，而且会让"我的"这个词失真。

## 三种结果的显示口径

| result | 含义 | 面板怎么处理 |
|---|---|---|
| `success` | 做成了 | 正常 |
| `failure` | 尝试了但失败 | 标红，并且**要显示 reason** |
| `denied` | 越权被拒 | 标红，并且**要显示 reason** |

`failure` / `denied` 必须进历史：用户"以为删掉了、其实被拒"是最需要回看的情况。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit import AuditLog, AuditResult
from app.models.user import User

logger = logging.getLogger(__name__)

#: 默认不展示的动作前缀 / 全名。
#:
#: - `auth.` 登录相关：占 54%，且与"我改过什么"无关；
#: - `rag.search`：读操作，一次问答多轮，噪音极大。
#:
#: 用**前缀**而不是全名单：`auth.login.success` / `auth.login.failed` /
#: `auth.login.blocked` 三个都要滤，写成前缀以后新增 `auth.*` 自动覆盖。
NOISE_PREFIXES = ("auth.",)
NOISE_ACTIONS = frozenset({"rag.search"})

#: 每页上限。历史面板是"回看最近做了什么"，不是全量检索。
MAX_PAGE_SIZE = 100


@dataclass
class ActivityItem:
    id: str
    action: str
    result: str
    target_type: str | None
    target_id: str | None
    reason: str | None
    detail: dict | None
    created_at: datetime


@dataclass
class ActivityPage:
    items: list[ActivityItem]
    total: int
    page: int
    page_size: int


def is_noise(action: str) -> bool:
    """这条动作该不该从"我的操作历史"里滤掉。

    单独成函数是为了能被单测直接调用 —— 之前这类"过滤规则"写在
    where 条件里，改错了只会表现为"历史里少了几条"，没人会发现。
    """
    if action in NOISE_ACTIONS:
        return True
    return any(action.startswith(prefix) for prefix in NOISE_PREFIXES)


def _conditions(viewer: User, include_noise: bool) -> list:
    """查询条件。

    `actor_id == viewer.id` **永远**在里面，没有角色分支（见模块注释）。
    额外加 `actor_email` 兜底：历史数据里可能有 `actor_id` 为空但邮箱已写的行
    （早期版本或账号重建），只按 id 过滤会让那些记录消失。
    """
    conditions = [
        (AuditLog.actor_id == viewer.id) | (AuditLog.actor_email == viewer.email)
    ]
    if not include_noise:
        conditions.append(~AuditLog.action.like("auth.%"))
        for action in NOISE_ACTIONS:
            conditions.append(AuditLog.action != action)
    return conditions


def list_activity(
    db: Session,
    *,
    viewer: User,
    page: int = 1,
    page_size: int = 20,
    include_noise: bool = False,
) -> ActivityPage:
    """列出当前用户自己的操作记录（默认滤掉登录与检索噪音）。"""
    page = max(1, page)
    page_size = max(1, min(MAX_PAGE_SIZE, page_size))
    conditions = _conditions(viewer, include_noise)

    total = db.scalar(select(func.count()).select_from(AuditLog).where(*conditions)) or 0
    rows = db.scalars(
        select(AuditLog)
        .where(*conditions)
        .order_by(AuditLog.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return ActivityPage(
        items=[
            ActivityItem(
                id=str(row.id),
                action=row.action,
                result=row.result,
                target_type=row.target_type,
                target_id=row.target_id,
                reason=row.reason,
                detail=row.detail,
                created_at=row.created_at,
            )
            for row in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def counts_by_result(db: Session, *, viewer: User) -> dict[str, int]:
    """按结果统计条数。给面板顶部那行"共 N 条，其中 M 条没成功"用。

    只统计非噪音记录，口径与 `list_activity` 一致 —— 两处口径不同时，
    会出现"顶部说 40 条、列表只有 12 条"的困惑，而用户会以为丢了数据。
    """
    base = _conditions(viewer, include_noise=False)
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*base)) or 0
    # 与 `list_activity` 用同一组条件，只是多一个 result 过滤
    failed = (
        db.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(*base, AuditLog.result != AuditResult.success.value)
        )
        or 0
    )
    return {"total": total, "not_success": failed}


__all__ = [
    "MAX_PAGE_SIZE",
    "NOISE_ACTIONS",
    "NOISE_PREFIXES",
    "ActivityItem",
    "ActivityPage",
    "counts_by_result",
    "is_noise",
    "list_activity",
]
