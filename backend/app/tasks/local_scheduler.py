# -*- coding: utf-8 -*-
"""内置定时调度（2026-11-27 新增）。

## 为什么不用 Celery

项目里 Celery 那套是完整的（`tasks/celery_app.py` + `tasks/jobs.py` + 业务逻辑
`services/scheduler.py` 都有测试），但**运行时从来没被启动过**：

- `REDIS_ENABLED=false`（Celery 需要 Redis 当 broker）
- `start-demo.bat` 里没有任何 worker / beat 进程

后果是「按计划检索」（FR1.1）和「定时发送简报」（FR1.5）在代码上成立、
在测试里通过、**在真机上永远不触发**。这类"写完但是关的"功能比没有更危险 ——
没人会去测一个以为已经好的东西。

所以这里用**标准库线程**补一条真正会跑的路径：

| | Celery | 本模块 |
|---|---|---|
| 需要 Redis | 是 | **否** |
| 需要多进程 | 是（worker + beat） | **否**（daemon 线程） |
| 适合场景 | 多机、任务量大的生产环境 | **单机私有化部署 / 演示** |
| 代码量 | 两个配置文件 + 部署脚本 | 一个文件 |

**Celery 那套保留不动**：将来真的要多机部署，把它接上 Redis 就能用，
业务逻辑在 `services/scheduler.py` 里是共用的，两条路都调同一批函数。

## 三个必须做对的细节

1. **daemon 线程 + 可停**：进程退出时线程不能挂住解释器；
   `stop()` 用 Event 让当前 sleep 立刻返回，不等满一个周期。
2. **单次异常不能杀死循环**：`run_due_searches` 内部已经逐源 try/except，
   但**外层仍要再包一层** —— 数据库连接断掉、磁盘满这类错误会从里层漏出来，
   一旦漏出去、线程就死了，而"线程死了"没有任何外部信号，只会表现为
   "定时任务从此不再执行"。所以每轮都要 try/except + 记日志。
3. **不允许重入**：一轮扫描可能超过扫描间隔（外部源慢的时候），
   两个线程同时改同一批 `last_run_at` 会重复检索。用 `Lock` 的 `acquire(blocking=False)`
   直接跳过本轮，比排队更合适 —— 排队的意义是"晚一点跑"，而下一轮很快就到了。

## 为什么默认关闭，靠 .env 打开

配置默认 `SCHEDULER_ENABLED=false`：测试、CI、以及任何不想要后台线程的场景
都不该被它影响。演示环境在 `backend/.env` 里显式打开。

conftest 里还强制置 false —— 因为 `.env` 会被 `get_settings()` 读到，
只靠默认值挡不住（环境变量优先级高于 .env）。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.services import scheduler as scheduler_service

logger = logging.getLogger(__name__)

#: 线程名。排查时 `py-spy dump` / 日志里能直接认出是它。
THREAD_NAME = "scia-local-scheduler"


class LocalScheduler:
    """按固定间隔执行「到期的定时检索」与「到期的简报发送」。

    用法（由 `app/main.py` 的 lifespan 负责）：

        sch = LocalScheduler()
        sch.start()
        ...
        sch.stop(timeout=5)
    """

    def __init__(
        self,
        *,
        scan_interval_seconds: int | None = None,
        brief_interval_seconds: int | None = None,
        initial_delay_seconds: int | None = None,
    ) -> None:
        settings = get_settings()
        # 扫描间隔用分钟配置（与 Celery beat 同一份配置），这里换算成秒
        self._search_interval = (
            scan_interval_seconds
            if scan_interval_seconds is not None
            else max(60, settings.SCHEDULED_SEARCH_SCAN_MINUTES * 60)
        )
        self._brief_interval = (
            brief_interval_seconds
            if brief_interval_seconds is not None
            else max(10, settings.BRIEF_DISPATCH_INTERVAL_SECONDS)
        )
        # 首次延迟：让 uvicorn 完成启动、前端挂载、连接池预热之后再动。
        # 设成 0 会和启动流程抢资源，日志也会混在一起看不清谁是谁。
        self._initial_delay = (
            initial_delay_seconds
            if initial_delay_seconds is not None
            else max(0, settings.SCHEDULER_INITIAL_DELAY_SECONDS)
        )

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: 防重入：一轮没跑完就跳过本轮，而不是排队
        self._lock = threading.Lock()
        self._runs = 0
        self._last_summary: dict[str, Any] | None = None
        self._last_error: str | None = None

    # ---------------------------------------------------------------- 状态
    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stats(self) -> dict[str, Any]:
        """供健康检查/排查用。**不暴露给普通用户接口**，只在日志与 /readyz 里。"""
        return {
            "running": self.running,
            "search_interval_seconds": self._search_interval,
            "brief_interval_seconds": self._brief_interval,
            "initial_delay_seconds": self._initial_delay,
            "rounds": self._runs,
            "last_summary": self._last_summary,
            "last_error": self._last_error,
        }

    # ---------------------------------------------------------------- 生命周期
    def start(self) -> None:
        if self.running:
            logger.info("本地调度已在运行，忽略重复启动")
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name=THREAD_NAME, daemon=True
        )
        self._thread.start()
        logger.info(
            "本地调度已启动：首轮 %ss 后，检索每 %ss、简报每 %ss",
            self._initial_delay,
            self._search_interval,
            self._brief_interval,
        )

    def stop(self, *, timeout: float = 5.0) -> None:
        """停止线程。

        `Event.set()` 会让正在 sleep 的那一轮立刻醒来退出，不必等满一个周期
        —— 否则关服务要卡 15 分钟，谁都会直接 kill 进程。
        """
        if self._thread is None:
            return
        self._stop.set()
        self._thread.join(timeout=timeout)
        if self._thread.is_alive():
            # daemon 线程不会阻止解释器退出，这里只是如实记一笔
            logger.warning("本地调度线程未在 %.0fs 内退出（daemon，不影响进程退出）", timeout)
        else:
            logger.info("本地调度已停止")
        self._thread = None

    # ---------------------------------------------------------------- 主循环
    def _loop(self) -> None:
        if self._initial_delay and self._stop.wait(self._initial_delay):
            return

        # 用"下一次该跑的时刻"而不是"睡固定时长"：
        # 每轮实际耗时不同，睡固定时长会让周期漂移（跑 5 秒 + 睡 900 秒 = 905 秒一轮）。
        next_search = 0.0  # 首轮立即执行（关键词组可能已经过期很久）
        next_brief = 0.0

        while not self._stop.is_set():
            now = time.monotonic()

            if now >= next_search:
                self._tick("search", scheduler_service.run_due_searches)
                next_search = now + self._search_interval
            if now >= next_brief:
                self._tick("brief", scheduler_service.dispatch_due_briefs)
                next_brief = now + self._brief_interval

            # 睡到下一个最近的到期点，但最多 5 秒 —— 这样 stop() 最多 5 秒就能生效。
            # 用固定 1 秒轮询也可以，但 5 秒足够灵敏且唤醒次数少 5 倍。
            sleep_for = max(0.0, min(next_search, next_brief) - time.monotonic())
            if self._stop.wait(min(sleep_for, 5.0)):
                return

    def _tick(self, kind: str, fn) -> None:
        """执行一轮任务。**任何异常都在这里吃掉**，绝不让循环退出。"""
        if not self._lock.acquire(blocking=False):
            logger.info("本地调度上一轮尚未结束，跳过本轮 %s", kind)
            return
        try:
            with SessionLocal() as db:
                summary = fn(db)
            self._runs += 1
            self._last_summary = {"kind": kind, **summary}
            # 只在真的有事发生时打 info：每 15 分钟一条"无事发生"会淹掉日志
            if summary.get("due_groups") or summary.get("dispatched"):
                logger.info("本地调度 %s 完成：%s", kind, summary)
            else:
                logger.debug("本地调度 %s：无到期项", kind)
        except Exception as exc:  # noqa: BLE001 - 必须吃掉，否则线程死掉且无信号
            self._last_error = f"{kind}: {type(exc).__name__}: {exc}"
            logger.exception("本地调度 %s 执行失败（线程继续）", kind)
        finally:
            self._lock.release()


#: 全局单例。**延迟创建**：模块导入时不读配置，
#: 否则 `import app.tasks.local_scheduler` 就会触发 `get_settings()`，
#: 而工具脚本（如评测器）只想读一个函数时会平白多一次配置读取。
_scheduler: LocalScheduler | None = None
_scheduler_lock = threading.Lock()


def get_local_scheduler() -> LocalScheduler:
    """取（或首次创建）全局调度实例。"""
    global _scheduler
    with _scheduler_lock:
        if _scheduler is None:
            _scheduler = LocalScheduler()
        return _scheduler
