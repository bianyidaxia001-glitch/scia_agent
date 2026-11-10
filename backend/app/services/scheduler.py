"""定时任务业务逻辑（FR1.1 按计划检索 / FR1.5 定时发送）。

把「该做什么」与「什么时候被调用」分开：
- 这里实现可测试的业务逻辑（用任意 Session 调用）；
- Celery 任务（app/tasks/jobs.py）只负责开会话、调用本模块、记录日志。

到期判定：关键词组的 schedule 为 daily/weekly 时，若从未执行或距上次执行已超过一个周期，
即视为到期——这样 Beat 只需固定间隔扫描，不必为每个组单独排期。
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit import AuditAction
from app.models.brief import Brief, BriefStatus
from app.models.search import KeywordGroup, ScheduleFrequency
from app.models.user import User, UserStatus
from app.services import briefing
from app.services.audit import record_audit
from app.services.search import auto_import, runner

logger = logging.getLogger(__name__)

PERIOD_HOURS = {
    ScheduleFrequency.daily.value: 24,
    ScheduleFrequency.weekly.value: 24 * 7,
}


def find_due_groups(db: Session, *, now: datetime | None = None) -> list[KeywordGroup]:
    """找出到期需要执行的关键词组。

    条件：启用 + 计划为 daily/weekly + 创建者账号已审核通过 + 距上次执行已超过一个周期。
    """
    moment = now or datetime.now(UTC)
    groups = db.scalars(
        select(KeywordGroup).where(
            KeywordGroup.enabled.is_(True),
            KeywordGroup.schedule.in_(list(PERIOD_HOURS)),
        )
    ).all()

    due: list[KeywordGroup] = []
    for group in groups:
        owner = db.get(User, group.owner_id)
        if owner is None or owner.status != UserStatus.approved.value:
            # 创建者停用/删除后不再代其执行检索
            continue
        period_hours = PERIOD_HOURS.get(group.schedule)
        if period_hours is None:
            continue
        if group.last_run_at is None:
            due.append(group)
            continue
        last_run = group.last_run_at
        if last_run.tzinfo is None:
            last_run = last_run.replace(tzinfo=UTC)
        if moment - last_run >= timedelta(hours=period_hours):
            due.append(group)
    return due


def run_due_searches(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """执行到期的定时检索，返回执行摘要。"""
    due_groups = find_due_groups(db, now=now)
    executed = 0
    total_results = 0
    total_imported = 0
    failed_sources: list[str] = []

    for group in due_groups:
        owner = db.get(User, group.owner_id)
        if owner is None:
            continue
        try:
            runs = runner.run_group(db, group=group, actor=owner, sources=list(group.sources or []))
        except Exception as exc:
            logger.exception("定时检索执行失败 group=%s", group.id)
            record_audit(
                db,
                action=AuditAction.scheduled_search,
                actor=owner,
                target_type="keyword_group",
                target_id=group.id,
                reason=str(exc)[:500],
                detail={"result": "failed"},
            )
            continue

        executed += 1
        total_results += sum(run.result_count for run in runs)
        failed_sources.extend(run.source for run in runs if run.status != "success")

        # 自动入库（默认关闭，由 SEARCH_AUTO_IMPORT_ENABLED 控制）。
        # 逐源失败不阻断：某一源入库出错只记日志，其余源与其它关键词组继续。
        auto_imported = 0
        for run in runs:
            if run.status != "success":
                continue
            try:
                result = auto_import.auto_import_run(db, run=run, actor=owner)
                auto_imported += int(result.get("imported", 0))
            except Exception:
                # 必须回滚：auto_import_run 只在末尾 commit，中途失败会在会话里留下
                # 半成品变更。不回滚的话会话进入 failed 状态，后续关键词组的审计写入
                # 会连带报 PendingRollbackError，一个源出错拖垮整轮扫描。
                db.rollback()
                logger.warning("定时检索自动入库失败 run=%s", run.id, exc_info=True)
        total_imported += auto_imported

        record_audit(
            db,
            action=AuditAction.scheduled_search,
            actor=owner,
            target_type="keyword_group",
            target_id=group.id,
            detail={
                "result": "success",
                "sources": [run.source for run in runs],
                "results": {run.source: run.result_count for run in runs},
                "auto_imported": auto_imported,
            },
        )

    return {
        "due_groups": len(due_groups),
        "executed_groups": executed,
        "total_results": total_results,
        "auto_imported": total_imported,
        "failed_sources": sorted(set(failed_sources)),
    }


def dispatch_due_briefs(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """发送到期且已通过审核的简报（FR1.5：审核通过后 ≤5 分钟发出）。

    未通过审核的简报**不会**在此被发送。
    """
    due_briefs = briefing.find_due_briefs(db, now=now)
    sent = 0
    failures: list[str] = []

    for brief in due_briefs:
        try:
            briefing.send_brief(db, brief=brief, actor=None)
            sent += 1
        except Exception as exc:
            logger.exception("简报定时发送失败 brief=%s", brief.id)
            failures.append(f"{brief.id}: {exc}")

    return {"due_briefs": len(due_briefs), "sent_briefs": sent, "failures": failures}


def count_pending_review(db: Session) -> int:
    """待审核简报数量（供运维看板/提醒使用）。"""
    return int(
        db.scalar(
            select(func.count())
            .select_from(Brief)
            .where(Brief.status == BriefStatus.pending_review.value)
        )
        or 0
    )
