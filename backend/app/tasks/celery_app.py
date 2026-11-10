"""Celery 应用与调度配置（FR1.1 按计划检索 / FR1.5 定时发送）。

启动方式（本地/容器均相同）：
    celery -A app.tasks.celery_app:celery_app worker -l info --pool=solo   # Windows 需 solo 池
    celery -A app.tasks.celery_app:celery_app beat -l info

两个周期任务：
- `run_scheduled_searches`：按固定间隔扫描到期关键词组并执行检索；
- `dispatch_due_briefs`：按固定间隔发送「已审核通过且到达发送时间」的简报。
"""

import logging

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

logger = logging.getLogger(__name__)

settings = get_settings()

celery_app = Celery(
    "scia",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.tasks.jobs"],
)

celery_app.conf.update(
    timezone="Asia/Shanghai",
    enable_utc=False,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    # 单任务最长 10 分钟（与 FR1.4「简报生成 ≤10 分钟」一致，超时即失败并留痕）
    task_time_limit=600,
    task_soft_time_limit=540,
    broker_connection_retry_on_startup=True,
    result_expires=3600,
)

celery_app.conf.beat_schedule = {
    # 定时检索：每 SCHEDULED_SEARCH_SCAN_MINUTES 分钟扫描一次到期关键词组
    "scan-scheduled-searches": {
        "task": "app.tasks.jobs.run_scheduled_searches",
        "schedule": crontab(minute=f"*/{max(1, min(59, settings.SCHEDULED_SEARCH_SCAN_MINUTES))}"),
    },
    # 简报发送：每 BRIEF_DISPATCH_INTERVAL_SECONDS 秒扫描一次待发送简报（保证 ≤5 分钟发送）
    "dispatch-due-briefs": {
        "task": "app.tasks.jobs.dispatch_due_briefs",
        "schedule": float(max(10, settings.BRIEF_DISPATCH_INTERVAL_SECONDS)),
    },
}
