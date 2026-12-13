"""异步任务服务（B2-5，2026-12-04）。

所有对 `Job.status` 的写入都必须经过本模块的 `transition()` —— 它是唯一入口，
负责校验状态流转合法性。绕过它直接 `job.status = ...` 会让状态机形同虚设。

## 五个状态怎么流转

```
queued ──start──▶ running ──succeed──▶ succeeded
   │                 │
   │                 ├──fail──▶ failed
   │                 └──cancel──▶ cancelled
   └──cancel────────────────────▶ cancelled
```

**不允许的流转**（`_ALLOWED` 之外一律抛 `IllegalTransition`）：

| 从 | 到 | 为什么不行 |
|---|---|---|
| succeeded | running | 结果已经写进 reviews 表了，重跑就是重复生成 |
| failed | succeeded | 同一个 job 不能「失败后又成功」，那是两个 job |
| cancelled | running | 取消是终态。要重来就新建 job（历史也才可查） |
| * | queued | queued 只是初始态，不能回退 |

## 取消竞态：为什么必须复查

`request_cancel()` 只置标记，不改 status —— 因为任务可能正在调用大模型
（同步、不可中断）。任务自己在**阶段之间的检查点**调 `check_cancelled()`
看到标记后才退出。

竞态窗口在这里：任务在检查点 A 之后、检查点 B 之前完成了最后一步（写结果 +
`transition(succeeded)`），而用户在这之间点了取消。若不复查，`request_cancel`
会把一个已经 succeeded 的 job 覆盖成「取消中」，前端显示「已取消」但结果其实存在。

所以 `request_cancel` 要**先判终态**：已是 succeeded / failed / cancelled 的直接返回
当前快照，不置标记。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.job import Job, JobStatus
from app.models.user import User, utcnow


class IllegalTransition(Exception):
    """状态流转不合法。带上 from/to 便于定位是哪个任务踩的。"""

    def __init__(self, current: str, target: str) -> None:
        self.current = current
        self.target = target
        super().__init__(f"任务状态不能从 {current} 变成 {target}")


# 允许的流转。键是当前状态，值是可去到的状态集合。
_ALLOWED: dict[str, set[str]] = {
    JobStatus.queued.value: {JobStatus.running.value, JobStatus.cancelled.value},
    JobStatus.running.value: {
        JobStatus.succeeded.value,
        JobStatus.failed.value,
        JobStatus.cancelled.value,
    },
    # 终态：不允许再变
    JobStatus.succeeded.value: set(),
    JobStatus.failed.value: set(),
    JobStatus.cancelled.value: set(),
}

#: 终态集合：到了这里就不可再变
TERMINAL: frozenset[str] = frozenset(
    {JobStatus.succeeded.value, JobStatus.failed.value, JobStatus.cancelled.value}
)


def enqueue(
    db: Session,
    *,
    owner: User,
    kind: str,
    title: str = "",
    payload: dict[str, Any] | None = None,
    project_id: uuid.UUID | None = None,
    progress_total: int = 0,
    commit: bool = True,
) -> Job:
    """建一条 queued 任务并返回。

    `commit=False` 是给「必须在同一个事务里建 job 和别的行」的场景用的
    （例如综述：先在事务里建 Review 行再建 job，任一失败都要回滚）。
    """
    job = Job(
        owner_id=owner.id,
        project_id=project_id,
        kind=kind,
        status=JobStatus.queued.value,
        title=title[:256],
        payload=payload,
        progress_total=progress_total,
    )
    db.add(job)
    if commit:
        db.commit()
        db.refresh(job)
    else:
        db.flush()
    return job


def transition(
    db: Session,
    job: Job,
    target: str,
    *,
    stage: str | None = None,
    error: str | None = None,
    error_code: str | None = None,
    result_ref: str | None = None,
    result_meta: dict[str, Any] | None = None,
    commit: bool = True,
) -> Job:
    """把任务切到 `target`，非法流转抛 `IllegalTransition`。

    副作用按目标状态约定：
    - 进 `running`：写 `started_at`
    - 进任一终态：写 `finished_at`；`failed` 时把 error/error_code 落库
    - `succeeded` 时若给了 `result_ref` / `result_meta` 一并写入
    """
    if target not in _ALLOWED.get(job.status, set()):
        raise IllegalTransition(job.status, target)

    now = utcnow()
    job.status = target
    if stage is not None:
        job.stage = stage
    if target == JobStatus.running.value:
        job.started_at = job.started_at or now
    if target in TERMINAL:
        job.finished_at = now
        # 阶段文字在终态没有意义，清掉 —— 否则前端浮窗会显示「已完成 · 正在校验引用」
        job.stage = None if stage is None else stage
    if target == JobStatus.failed.value:
        job.error = (error or "")[:4000] or None
        job.error_code = (error_code or None)
    if target == JobStatus.succeeded.value:
        if result_ref is not None:
            job.result_ref = result_ref
        if result_meta is not None:
            job.result_meta = result_meta

    if commit:
        db.commit()
        db.refresh(job)
    return job


def advance(
    db: Session,
    job: Job,
    *,
    current: int | None = None,
    total: int | None = None,
    stage: str | None = None,
    commit: bool = True,
) -> Job:
    """更新进度。不改 status —— 进度与状态是两件事。

    单独一个函数而不是塞进 `transition`：进度更新频率高（每篇文献一次），
    而 `transition` 要做状态校验 + 终态副作用，混在一起会让人误以为
    「更新进度也要传 target」。
    """
    if current is not None:
        job.progress_current = current
    if total is not None:
        job.progress_total = total
    if stage is not None:
        job.stage = stage
    if commit:
        db.commit()
        db.refresh(job)
    return job


def request_cancel(db: Session, job: Job, *, commit: bool = True) -> Job:
    """请求取消。终态任务直接返回，不置标记（防止覆盖已成功的结果）。

    为什么 queued 也能取消：任务可能排在队列里还没开始（BackgroundTasks 单进程
    下虽然少见，但多 worker 部署时会出现）。直接转 cancelled 更符合直觉。
    """
    if job.status in TERMINAL:
        return job

    if job.status == JobStatus.queued.value:
        # 还没开始，直接取消，不需要等检查点
        return transition(db, job, JobStatus.cancelled.value, commit=commit)

    job.cancel_requested = True
    if commit:
        db.commit()
        db.refresh(job)
    return job


def check_cancelled(db: Session, job: Job) -> bool:
    """任务在阶段之间的检查点调用。返回 True 表示「已置 cancelled，请立即退出」。

    这里**会**改 status —— 因为调用方是任务自己，它知道当前没有半成品要写。

    ## 为什么先 `refresh`

    `cancel_requested` 是**另一个请求**（另一个 Session）写的。本 Session 的
    身份映射里那个 job 对象不会自己更新 —— 生产环境靠 `expire_on_commit=True`
    在每次 commit 后过期重读「碰巧」是对的，但只要谁把 `expire_on_commit` 关掉
    （测试的 sessionmaker 就是关的），取消就**永远不生效**：任务跑完全程，
    用户看到「取消」点了没反应。

    显式 refresh 一次只多一条 SELECT（每章/每阶段一次），换来「不依赖会话配置」。
    """
    db.refresh(job)
    if job.status != JobStatus.running.value:
        return True
    if not job.cancel_requested:
        return False
    transition(db, job, JobStatus.cancelled.value)
    return True


def get_job(db: Session, job_id: uuid.UUID, *, owner: User) -> Job | None:
    """按 id 取任务，**只返回本人的**。别人的 job 返回 None（不区分「不存在」）。

    不区分是刻意的：区分会让接口变成「job id 存在性探针」。
    

    **读**：任务进度轮询；取消也复用它 —— 取消前必须先确认是本人任务。
    """
    return db.scalar(select(Job).where(Job.id == job_id, Job.owner_id == owner.id))


def list_jobs(
    db: Session,
    *,
    owner: User,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 20,
) -> list[Job]:
    """我的任务，按创建时间倒序。"""
    stmt = select(Job).where(Job.owner_id == owner.id)
    if kind:
        stmt = stmt.where(Job.kind == kind)
    if status:
        stmt = stmt.where(Job.status == status)
    return list(db.scalars(stmt.order_by(Job.created_at.desc()).limit(limit)).all())


def count_active(db: Session, *, owner: User) -> int:
    """还在跑的任务数。前端浮窗据此决定是否显示「有任务进行中」。"""
    return (
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.owner_id == owner.id,
                Job.status.in_([JobStatus.queued.value, JobStatus.running.value]),
            )
        )
        or 0
    )


def _as_utc(value: datetime | None) -> datetime | None:
    """把可能 naive 的时间补上 UTC。

    SQLite 在 SQLAlchemy 里把 `DateTime(timezone=True)` 存成 ISO 字符串，
    读回来是 **naive**；而 `utcnow()` 是 **aware**。直接相减会抛
    `TypeError: can't subtract offset-naive and offset-aware datetimes`
    —— 这个 500 是真实上线级 bug（不是只在测试里出现，`GET /jobs/{id}` 必崩）。

    本项目已有同一处坑的三份解法（`login_guard` / `scheduler` / `submission`），
    口径统一为「naive 视为 UTC」。
    """
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def elapsed_seconds(job: Job, *, now: datetime | None = None) -> int:
    """已耗时（秒）。未开始返回 0，已结束返回实际用时。

    前端浮窗要显示「已 42 秒」，用后端算而不是前端算 —— 前端时钟可能不准，
    而且用户刷新页面后前端计时器会从 0 开始。
    """
    started = _as_utc(job.started_at)
    if started is None:
        return 0
    end = _as_utc(job.finished_at) or _as_utc(now) or utcnow()
    return max(0, int((end - started).total_seconds()))


#: 「通常要多久」只在这些样本之间算中位数，且要求样本数够。
#: 少于这个数就不给估计 —— 3 条样本的"中位数"没有意义，
#: 而给一个错的估计比不给更糟（用户会盯着一个永远不动的进度条）。
TYPICAL_MIN_SAMPLES = 3

#: 估计值的合理区间（秒）。低于 5 秒不必显示（用户感觉不到）；
#: 高于 30 分钟说明历史数据里有异常样本，不采信。
TYPICAL_MIN_SECONDS = 5
TYPICAL_MAX_SECONDS = 1800


def typical_seconds(db: Session, kind: str) -> int | None:
    """同类任务的历史中位数耗时（秒）。样本不足返回 None。

    ## 为什么要这个（M6，2026-12-13）

    长任务只有转圈和「已 42 秒」，用户不知道还要等多久。
    实测一次综述生成要 26–49 秒 —— **足够长到让人怀疑卡死**，
    尤其演示时观众会问「它是不是挂了」。

    前端不该编一个固定值（比如"通常 30 秒"），因为不同 kind 差一个数量级：
    实验方案 39ms、选题 17s、综述 49s。**估计必须按 kind 分别算。**

    ## 为什么用中位数不用平均

    任务耗时是长尾分布：偶尔一次模型超时会拉出 120 秒的样本，
    平均值会被它拽偏。中位数对离群值不敏感。

    ## 为什么只统计成功的

    失败的任务往往**很早就挂了**（1–2 秒），把它们算进去会让估计偏低，
    用户按这个估计等，等到 5 秒还没完就以为卡了 —— 而正常要 49 秒。

    ## 为什么至少 3 个样本

    1–2 个样本的"中位数"就是一个观测值。给这种估计比不给更糟：
    用户会把它当承诺，超时后对系统的信任下降得比"没有估计"更快。
    """
    rows = db.execute(
        select(Job.started_at, Job.finished_at).where(
            Job.kind == kind,
            Job.status == JobStatus.succeeded.value,
            Job.started_at.is_not(None),
            Job.finished_at.is_not(None),
        )
    ).all()

    durations: list[float] = []
    for started, finished in rows:
        s, f = _as_utc(started), _as_utc(finished)
        if s is None or f is None:
            continue
        seconds = (f - s).total_seconds()
        if TYPICAL_MIN_SECONDS <= seconds <= TYPICAL_MAX_SECONDS:
            durations.append(seconds)

    if len(durations) < TYPICAL_MIN_SAMPLES:
        return None
    durations.sort()
    mid = len(durations) // 2
    median = (
        durations[mid]
        if len(durations) % 2
        else (durations[mid - 1] + durations[mid]) / 2
    )
    return int(round(median))
