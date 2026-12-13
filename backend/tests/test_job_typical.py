"""`jobs.typical_seconds` 的用例（M6，2026-12-13）。

## 这个函数的作用

回答「它还要多久」—— 长任务只有转圈时，用户会怀疑卡死（实测综述要 26–49 秒）。

## 三条规则各有一条用例

1. **样本够就返回中位数**（不是平均值 —— 耗时长尾，偶尔一次超时会拽偏平均）
2. **样本不足返回 None**（1–2 个样本的"中位数"就是一个观测值，
   给这种估计比不给更糟：用户会当承诺，超时后信任下降更快）
3. **只统计成功的**（失败的任务往往 1–2 秒就挂了，算进去会让估计偏低，
   用户按这个估计等，等到 5 秒没完就以为卡了 —— 而正常要 49 秒）

另有一条端到端用例：**跑中的任务才带估计，终态不带**（终态已知实际耗时，
再给"通常"没意义，而且每次轮询多查一次历史是白花钱）。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.job import Job, JobStatus
from app.services import jobs as jobs_service

KIND = "review"


def _make_job(
    db,
    owner,
    *,
    kind: str = KIND,
    status: str = JobStatus.succeeded.value,
    seconds: float | None = 30.0,
) -> Job:
    """造一条已完成的任务，`seconds` 为 None 表示还没结束。"""
    start = datetime.now(timezone.utc) - timedelta(seconds=120)
    job = Job(
        id=uuid.uuid4(),
        owner_id=owner.id,
        kind=kind,
        status=status,
        title=f"测试任务 {kind}",
        progress_current=0,
        progress_total=0,
        started_at=start,
        finished_at=(start + timedelta(seconds=seconds)) if seconds is not None else None,
    )
    db.add(job)
    db.commit()
    return job


def test_returns_median_not_mean(db, make_user) -> None:
    """返回的是**中位数**。离群值（180 秒）不该把估计拽偏。

    数据：20 / 20 / 30 / 180 秒。中位数 = 25，平均值 = 62.5。
    如果实现写成平均值，这条会红。
    """
    user = make_user(email="job-a@imut.edu.cn", username="job-a")
    for s in (20, 20, 30, 180):
        _make_job(db, user, seconds=s)

    result = jobs_service.typical_seconds(db, KIND)
    assert result == 25, (
        f"期望中位数 25，实际 {result} —— "
        "如果返回 62 说明用了平均值，长尾会把估计拽偏"
    )


def test_returns_none_when_samples_too_few(db, make_user) -> None:
    """样本不足（< 3）时返回 None，不编造估计。"""
    user = make_user(email="job-b@imut.edu.cn", username="job-b")
    _make_job(db, user, seconds=30)
    _make_job(db, user, seconds=40)

    assert jobs_service.typical_seconds(db, KIND) is None, (
        "只有 2 个样本却给了估计 —— 那不是中位数，是一个观测值"
    )


def test_ignores_failed_jobs(db, make_user) -> None:
    """只统计成功的。失败的任务往往很早挂掉，算进去会让估计偏低。"""
    user = make_user(email="job-c@imut.edu.cn", username="job-c")
    for s in (40, 45, 50):
        _make_job(db, user, seconds=s)
    # 三条 1 秒就失败的（模拟早挂）
    for _ in range(3):
        _make_job(db, user, status=JobStatus.failed.value, seconds=1)

    result = jobs_service.typical_seconds(db, KIND)
    assert result == 45, (
        f"期望 45（只看成功的），实际 {result}。"
        "把 1 秒的失败样本算进去会把估计拉到 1–45 之间，用户按它等会以为卡了"
    )


def test_ignores_jobs_without_timing(db, make_user) -> None:
    """没 started_at / finished_at 的行跳过（老数据或异常中断）。"""
    user = make_user(email="job-d@imut.edu.cn", username="job-d")
    for s in (30, 35, 40):
        _make_job(db, user, seconds=s)
    # 未结束的（finished_at 为空）
    _make_job(db, user, status="running", seconds=None)

    assert jobs_service.typical_seconds(db, KIND) == 35


def test_different_kinds_are_independent(db, make_user) -> None:
    """不同 kind 分开算 —— 实测选题 17s、综述 49s，混在一起毫无意义。"""
    user = make_user(email="job-e@imut.edu.cn", username="job-e")
    for s in (10, 12, 14):
        _make_job(db, user, kind="idea", seconds=s)
    for s in (45, 50, 55):
        _make_job(db, user, kind="review", seconds=s)

    assert jobs_service.typical_seconds(db, "idea") == 12
    assert jobs_service.typical_seconds(db, "review") == 50


def test_ignores_absurd_samples(db, make_user) -> None:
    """超出合理区间的样本不计入（少于 5 秒或超过 30 分钟）。

    少于 5 秒：用户感觉不到，给了估计也没意义。
    超过 30 分钟：多半是异常数据（进程挂起后恢复），采信会吓到用户。
    """
    user = make_user(email="job-f@imut.edu.cn", username="job-f")
    for s in (30, 35, 40):
        _make_job(db, user, seconds=s)
    _make_job(db, user, seconds=2)        # 太短
    _make_job(db, user, seconds=3600)     # 太长

    assert jobs_service.typical_seconds(db, KIND) == 35, (
        "异常样本被算进去了 —— 30 分钟那条会把中位数拽歪"
    )


def test_api_exposes_typical_only_for_running_jobs(client, db, make_user, bearer) -> None:
    """端到端：运行中的任务带 `typical_seconds`，终态不带。

    终态已经知道实际耗时了，再给"通常"毫无意义；而且每条轮询都多查一次历史
    是白花钱（轮询 2 秒一次，50 秒的任务要查 25 次）。
    """
    user = make_user(email="job-g@imut.edu.cn", username="job-g")
    for s in (40, 45, 50):
        _make_job(db, user, seconds=s)

    running = _make_job(db, user, status="running", seconds=None)
    resp = client.get(f"/api/v1/jobs/{running.id}", headers=bearer(user))
    assert resp.status_code == 200, resp.text
    assert resp.json()["typical_seconds"] == 45

    done = _make_job(db, user, seconds=42)
    resp2 = client.get(f"/api/v1/jobs/{done.id}", headers=bearer(user))
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["typical_seconds"] is None, (
        "终态任务不该给估计 —— 它已经结束了，实际耗时就在 elapsed_seconds 里"
    )
