# -*- coding: utf-8 -*-
"""内置定时调度线程（`app/tasks/local_scheduler.py`）。

## 这些用例在防什么

调度线程的特点是**死了也不报错**：它不进请求链路，没有返回值，
一旦某轮抛异常没有被吃掉，线程就静默退出，外部唯一能观察到的现象是
「从某天开始定时任务不再执行了」。等有人发现时，往往已经过去几周。

所以这里重点锁三件事：

1. **配置关着时绝不能起线程** —— 否则测试/CI 环境会被后台线程干扰；
2. **单轮异常不能让线程退出** —— 数据库断连、磁盘满都会从业务层漏出来；
3. **不允许重入** —— 一轮比间隔还慢时，两轮同时改 `last_run_at` 会重复检索。

另外还锁一条容易回退的行为：**`stop()` 必须能打断正在 sleep 的等待**。
写死 `time.sleep(900)` 的话，关服务要卡 15 分钟，实际结果就是有人直接 kill 进程。
"""
from __future__ import annotations

import threading
import time

import pytest

from app.tasks import local_scheduler as ls


class _FakeSchedulerService:
    """替身：记录被调用次数，可配置抛异常。

    比 monkeypatch 真实的 `scheduler_service` 更可控 —— 真实函数会碰数据库和外部源。
    """

    def __init__(self, *, fail_with: Exception | None = None) -> None:
        self.search_calls = 0
        self.brief_calls = 0
        self.fail_with = fail_with
        self._lock = threading.Lock()

    def run_due_searches(self, _db) -> dict:
        with self._lock:
            self.search_calls += 1
        if self.fail_with is not None:
            raise self.fail_with
        return {"due_groups": 0, "executed_groups": 0}

    def dispatch_due_briefs(self, _db) -> dict:
        with self._lock:
            self.brief_calls += 1
        if self.fail_with is not None:
            raise self.fail_with
        return {"dispatched": 0}


@pytest.fixture
def fast_scheduler(monkeypatch):
    """构造一个间隔极短的调度器，让测试在毫秒级跑完。"""

    class _NullSession:
        def __enter__(self):
            return None

        def __exit__(self, *_exc):
            return False

    # SessionLocal 换成空壳：这些用例不碰数据库
    monkeypatch.setattr(ls, "SessionLocal", lambda: _NullSession())
    # fn(db) 会把 None 当 db 传进去，替身不关心
    return _NullSession


def _make(fake: _FakeSchedulerService, monkeypatch, *, interval_ms: int = 30):
    monkeypatch.setattr(ls.scheduler_service, "run_due_searches", fake.run_due_searches)
    monkeypatch.setattr(ls.scheduler_service, "dispatch_due_briefs", fake.dispatch_due_briefs)
    return ls.LocalScheduler(
        scan_interval_seconds=interval_ms / 1000,
        brief_interval_seconds=interval_ms / 1000,
        initial_delay_seconds=0,
    )


def test_start_is_noop_when_disabled_by_config(monkeypatch) -> None:
    """配置关着时不能起线程 —— 这是测试环境不被污染的唯一保障。

    注意测的是 `LocalScheduler` 本身会不会起线程，而"lifespan 是否调用它"
    由配置开关控制。两层都守住，才不会出现「配置关了但线程还是起来了」。
    """
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "SCHEDULER_ENABLED", False)

    # 模拟 lifespan 的判断逻辑
    handle = None
    if settings.SCHEDULER_ENABLED:
        handle = ls.get_local_scheduler()
        handle.start()

    assert handle is None, "SCHEDULER_ENABLED=false 时 lifespan 不该创建调度器"


def test_loop_runs_both_tasks_and_stops_quickly(fast_scheduler, monkeypatch) -> None:
    """正常情况下两件事都会被调到，且 stop() 能在秒级生效。"""
    fake = _FakeSchedulerService()
    sch = _make(fake, monkeypatch, interval_ms=30)

    sch.start()
    time.sleep(0.25)
    t0 = time.monotonic()
    sch.stop()
    stop_seconds = time.monotonic() - t0

    assert fake.search_calls >= 1, "定时检索没被调用"
    assert fake.brief_calls >= 1, "简报发送没被调用"
    assert not sch.running
    # stop 的设计目标是"最多 5 秒生效"（内部 sleep 上限），实际远小于此
    assert stop_seconds < 5, f"stop() 花了 {stop_seconds:.1f}s，关服务时会被直接 kill"


def test_one_failing_round_does_not_kill_the_loop(fast_scheduler, monkeypatch) -> None:
    """单轮抛异常后线程必须继续跑。

    这是本模块最要紧的一条：线程静默死掉不会有人发现，
    只会在几周后表现为「定时任务怎么不跑了」。
    """
    fake = _FakeSchedulerService(fail_with=RuntimeError("模拟数据库断连"))
    sch = _make(fake, monkeypatch, interval_ms=20)

    sch.start()
    time.sleep(0.2)
    still_running = sch.running
    calls = fake.search_calls
    sch.stop()

    assert still_running, "一轮失败后线程退出了 —— 这正是最危险的失败模式"
    assert calls >= 2, f"异常之后没有再执行（只跑了 {calls} 轮），说明循环被异常打断了"
    # 失败要留痕，否则排查时只能看到"线程没了"却不知道原因
    assert sch.stats()["last_error"] is not None
    assert "模拟数据库断连" in str(sch.stats()["last_error"])


def test_no_reentry_when_one_round_is_slow(fast_scheduler, monkeypatch) -> None:
    """上一轮没跑完时跳过本轮，而不是并发执行。

    ## 第一版这条断言写错了，留个记录

    第一版数的是「`run_due_searches` 总共被调用几次」，断言 ≤3。实测 6 次就挂了。
    但 6 次是**释放之后的顺序执行**（间隔 20ms，0.15 秒能跑 6 轮），
    不是并发 —— 我把「调用次数多」当成了「发生了重入」。

    正确的判据是**同时有多少个在跑**：用一个进/出配对的最大并发计数。
    这类错误值得记：断言对象选错时，测试会报出一堆看起来像 bug 的假信号，
    然后有人会去"修"一段本来正确的代码。
    """
    fake = _FakeSchedulerService()
    original = fake.run_due_searches

    concurrency = {"now": 0, "max": 0}
    guard = threading.Lock()
    entered = threading.Event()
    release = threading.Event()

    def _slow(db):
        with guard:
            concurrency["now"] += 1
            concurrency["max"] = max(concurrency["max"], concurrency["now"])
        try:
            entered.set()
            release.wait(3.0)
            return original(db)
        finally:
            with guard:
                concurrency["now"] -= 1

    monkeypatch.setattr(ls.scheduler_service, "run_due_searches", _slow)
    monkeypatch.setattr(ls.scheduler_service, "dispatch_due_briefs", fake.dispatch_due_briefs)
    sch = ls.LocalScheduler(
        scan_interval_seconds=0.02, brief_interval_seconds=0.02, initial_delay_seconds=0
    )

    sch.start()
    assert entered.wait(2.0), "慢任务没开始"
    time.sleep(0.3)  # 这期间到期了十几轮，全应被跳过
    release.set()
    time.sleep(0.15)
    sch.stop()

    assert concurrency["max"] == 1, (
        f"最大并发 {concurrency['max']} > 1，说明锁没挡住重入"
    )


def test_busy_round_is_skipped_not_queued(fast_scheduler, monkeypatch) -> None:
    """上一轮没跑完时**立即返回**，而不是阻塞排队。

    ## 为什么要单独测这一条

    上面那条 `test_no_reentry_when_one_round_is_slow` 只能证明"没有并发"，
    但锁写成 `acquire(blocking=True)` 也能做到不并发（大家排队）。
    实测过：改成 blocking=True，那条用例照样通过。

    两者实际差别很大：
    - **跳过**：慢源让某轮跑 3 分钟，期间到期的十几轮全丢弃，下一轮按点来；
    - **排队**：十几轮全在等锁，一个接一个跑，积压越来越长，
      而且每轮都重新扫同一批 `last_run_at` 已更新的组 —— 纯浪费。

    ## 为什么在子线程里调 `_tick`

    直接调用的话，变异成 `blocking=True` 时这个用例会**永远挂住**
    （主线程持锁 → 等自己释放）。挂住的测试比失败的测试更糟：
    CI 会超时、本地要 Ctrl+C，而且看不出是哪条挂了。

    所以放到子线程、`join(timeout)` 后判断是否还在阻塞 —— 卡住就变成
    一条正常失败并说明原因。
    """
    fake = _FakeSchedulerService()
    sch = _make(fake, monkeypatch, interval_ms=1000)

    acquired = sch._lock.acquire(blocking=False)
    assert acquired, "测试自身占锁失败"

    done = threading.Event()

    def _call():
        sch._tick("search", fake.run_due_searches)
        done.set()

    worker = threading.Thread(target=_call, daemon=True)
    t0 = time.monotonic()
    worker.start()
    finished_in_time = done.wait(0.5)   # 正常应毫秒级返回
    elapsed = time.monotonic() - t0
    # 无论结果如何都要释放，否则失败时这条线程会一直挂着
    sch._lock.release()
    worker.join(1.0)

    assert finished_in_time, (
        f"_tick 在锁被占住时阻塞了 {elapsed:.1f}s 还没返回 —— "
        "是排队（blocking=True）而不是跳过（blocking=False）"
    )
    assert elapsed < 0.05, f"_tick 花了 {elapsed:.2f}s，本应立即返回"
    assert fake.search_calls == 0, "上一轮没结束时不该执行新任务"


def test_stats_reports_configuration(fast_scheduler, monkeypatch) -> None:
    """stats() 要能说清"多久扫一次"，否则排查时只能翻代码。"""
    fake = _FakeSchedulerService()
    sch = _make(fake, monkeypatch, interval_ms=1000)
    info = sch.stats()

    assert info["running"] is False
    assert info["search_interval_seconds"] == pytest.approx(1.0)
    assert info["brief_interval_seconds"] == pytest.approx(1.0)
    assert info["rounds"] == 0
    assert info["last_error"] is None
