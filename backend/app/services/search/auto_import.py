"""检索命中的自动入库（A-1）。

## 为什么单独成模块

`runner.import_hits()` 是"用户点了导入"这条路径的实现，它假设调用方已经做过权限校验
与命中筛选。定时任务没有登录用户，也不能弹窗让人挑，因此需要一层"自动决策"：

- 谁有权写入？——关键词组的 owner（命中属于他，文献也归他）。
- 哪些命中值得入？——相关性分数达到阈值，且尚未导入。
- 一次最多入多少？——上限护栏，防止一次误配把整批结果灌进文献库。

这一层只做筛选与调用，去重、建分块、审计都复用 import_hits 的既有实现，
不重复实现，也就不会出现"手动导入建了分块、自动导入忘了建"的分叉。

## 默认关闭的理由

自动写入是无人值守的副作用。默认关闭、显式开启，符合项目对"未实现或未启用能力
如实披露"的一贯处理方式；开启后每次执行都会落一条 `search.auto_import` 审计，
带候选数 / 入库数 / 跳过数，便于事后解释"这批文献是怎么进来的"。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.core.config import get_settings
from app.models.audit import AuditAction
from app.models.search import KeywordGroup, SearchHit, SearchHitState, SearchRun
from app.models.user import User
from app.services.audit import record_audit
from app.services.search import runner

logger = logging.getLogger(__name__)


def auto_import_run(
    db: Session,
    *,
    run: SearchRun,
    actor: User,
    enabled: bool | None = None,
    min_score: float | None = None,
    max_hits: int | None = None,
    request: Request | None = None,
) -> dict[str, Any]:
    """把一次检索运行中"够格"的命中自动导入文献库，返回执行摘要。

    参数为 None 时回落到配置项，便于测试注入而无需改环境变量。

    返回的摘要字段含义：
    - `candidates`：本次运行产生的命中总数
    - `imported`：实际新建的文献数
    - `skipped_duplicate`：文献库中已存在而跳过
    - `skipped_low_score`：相关性分数未达阈值
    - `skipped_over_limit`：超过单次上限被截断
    - `disabled`：开关关闭时的原因说明
    """
    settings = get_settings()
    if enabled is None:
        enabled = settings.SEARCH_AUTO_IMPORT_ENABLED
    if min_score is None:
        min_score = settings.SEARCH_AUTO_IMPORT_MIN_SCORE
    if max_hits is None:
        max_hits = settings.SEARCH_AUTO_IMPORT_MAX_HITS

    summary: dict[str, Any] = {
        "enabled": bool(enabled),
        "candidates": 0,
        "imported": 0,
        "skipped_duplicate": 0,
        "skipped_low_score": 0,
        "skipped_over_limit": 0,
    }

    if not enabled:
        summary["disabled"] = "SEARCH_AUTO_IMPORT_ENABLED=false"
        return summary

    candidates = list(
        db.scalars(select(SearchHit).where(SearchHit.run_id == run.id)).all()
    )
    summary["candidates"] = len(candidates)
    if not candidates:
        return summary

    # 已导入的命中不再参与：否则每轮扫描都会重复统计"候选"，摘要失去意义
    pending = [hit for hit in candidates if hit.state != SearchHitState.imported.value]
    eligible = [hit for hit in pending if (hit.relevance_score or 0.0) >= min_score]
    summary["skipped_low_score"] = len(pending) - len(eligible)

    # 稳定排序：分数高的优先，同分按标题保证可复现，避免每次扫描入库的条目漂移
    eligible.sort(key=lambda h: (-(h.relevance_score or 0.0), h.title or ""))
    if len(eligible) > max_hits:
        summary["skipped_over_limit"] = len(eligible) - max_hits
        eligible = eligible[:max_hits]

    if not eligible:
        return summary

    created, skipped = runner.import_hits(
        db,
        actor=actor,
        hits=eligible,
        visibility=_default_visibility(),
        tags=[],
        request=request,
    )
    summary["imported"] = len(created)
    summary["skipped_duplicate"] = len(skipped)

    # 单独记一条 auto_import 审计：import_hits 内部记的是 search.import（手动导入的语义），
    # 无人值守的自动写入必须能与人工操作区分开，否则事后无法判断文献是谁带进来的。
    record_audit(
        db,
        action=AuditAction.search_auto_import,
        actor=actor,
        target_type="search_run",
        target_id=run.id,
        detail={
            "candidates": summary["candidates"],
            "imported": summary["imported"],
            "skipped_duplicate": summary["skipped_duplicate"],
            "skipped_low_score": summary["skipped_low_score"],
            "skipped_over_limit": summary["skipped_over_limit"],
            "min_score": min_score,
            "max_hits": max_hits,
        },
        request=request,
    )
    db.commit()

    logger.info(
        "自动入库完成 run=%s 候选=%d 入库=%d 重复=%d 低分=%d 超限=%d",
        run.id,
        summary["candidates"],
        summary["imported"],
        summary["skipped_duplicate"],
        summary["skipped_low_score"],
        summary["skipped_over_limit"],
    )
    return summary


def _default_visibility():
    """自动入库的文献默认私有。

    刻意不跟随关键词组的可见性：检索配置是个人偏好，而文献入库涉及可见范围，
    两者不应隐式绑定。需要共享时由用户显式改可见性，避免"改了个检索配置导致
    全部文献突然对团队开放"这种越权副作用。
    """
    from app.models.document import DocumentVisibility

    return DocumentVisibility.private


def summarize_for_group(
    db: Session, *, group: KeywordGroup, actor: User
) -> dict[str, int]:
    """统计某关键词组下"尚未入库且够格"的命中数，供前端展示预期入库量。

    只做计数，不写库；用于让用户在打开自动入库前先看到会影响多少条目。
    """
    settings = get_settings()
    rows = db.execute(
        select(SearchHit)
        .where(
            SearchHit.group_id == group.id,
            SearchHit.state != SearchHitState.imported.value,
        )
    ).scalars()
    total = 0
    eligible = 0
    for hit in rows:
        total += 1
        if (hit.relevance_score or 0.0) >= settings.SEARCH_AUTO_IMPORT_MIN_SCORE:
            eligible += 1
    return {"pending": total, "eligible": eligible}
