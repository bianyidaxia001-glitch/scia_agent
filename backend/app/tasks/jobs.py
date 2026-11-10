"""Celery 任务封装：只负责「开数据库会话 → 调用业务逻辑 → 记日志」。

业务逻辑都在 app/services/scheduler.py，便于用任意会话直接单测，
无需依赖 Broker/Worker。
"""

import logging

from app.db.session import SessionLocal
from app.services import scheduler
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.jobs.run_scheduled_searches")
def run_scheduled_searches() -> dict:
    """扫描并执行到期的定时检索。"""
    with SessionLocal() as db:
        summary = scheduler.run_due_searches(db)
    logger.info("定时检索完成：%s", summary)
    return summary


@celery_app.task(name="app.tasks.jobs.dispatch_due_briefs")
def dispatch_due_briefs() -> dict:
    """发送已审核通过且到达发送时间的简报。"""
    with SessionLocal() as db:
        summary = scheduler.dispatch_due_briefs(db)
    logger.info("简报定时发送完成：%s", summary)
    return summary
