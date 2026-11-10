"""Celery 定时任务包。

注意：这里**不**再导出 `celery_app` 实例，避免包属性与子模块名 `celery_app` 冲突
（否则 `from app.tasks import celery_app` 会拿到实例而非模块，容易踩坑）。
统一使用 `from app.tasks.celery_app import celery_app`。
"""
