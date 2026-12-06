"""任务状态机与取消竞态（B2-5）。

## 为什么这几条必须钉死

`jobs` 是 6 个生成功能的底座。状态机一旦有漏洞，表现全是**静默的数据错误**：

- 允许 `succeeded → running`：用户看到「重新生成中」，但 `reviews` 表里上一份结果
  还在，最后变成两份结果指向同一个 job。
- 取消不复查终态：用户点取消，后端其实已经写完了结果，前端显示「已取消」
  而结果存在 —— 用户会再点一次，重复生成。
- `check_cancelled` 只看标记不看 status：一个已 succeeded 的任务被检查点时
  发现标记，会把自己改成 cancelled，**覆盖掉成功状态**。

这些都不是语法错，也不会有异常日志，只能靠用例钉住。
"""

import uuid

import pytest

from app.models.job import Job, JobKind, JobStatus
from app.services import jobs as jobs_service


def _job(db, owner, **kwargs) -> Job:
    """建一条 queued 任务（走 service，保证与生产同一条路径）。"""
    return jobs_service.enqueue(
        db,
        owner=owner,
        kind=kwargs.pop("kind", JobKind.review.value),
        title=kwargs.pop("title", "生成文献综述：增材制造"),
        **kwargs,
    )


def test_enqueue_defaults_to_queued(db, make_user) -> None:
    """新建任务默认 queued，且没有 started_at / finished_at。"""
    user = make_user()
    job = _job(db, user, payload={"topic": "增材制造"}, progress_total=6)

    assert job.status == JobStatus.queued.value
    assert job.progress_current == 0
    assert job.progress_total == 6
    assert job.started_at is None
    assert job.finished_at is None
    assert job.cancel_requested is False
    assert job.payload == {"topic": "增材制造"}


def test_full_happy_path_queued_running_succeeded(db, make_user) -> None:
    """queued → running → succeeded：started_at 在 running 时写，finished_at 在终态写。"""
    user = make_user()
    job = _job(db, user, progress_total=3)

    jobs_service.transition(db, job, JobStatus.running.value, stage="正在选文献")
    assert job.status == JobStatus.running.value
    assert job.started_at is not None
    assert job.finished_at is None
    assert job.stage == "正在选文献"

    jobs_service.advance(db, job, current=2, total=3, stage="正在生成")
    assert job.progress_current == 2
    assert job.status == JobStatus.running.value  # 进度不改状态

    result_id = uuid.uuid4()
    jobs_service.transition(
        db, job, JobStatus.succeeded.value, result_ref=str(result_id)
    )
    assert job.status == JobStatus.succeeded.value
    assert job.finished_at is not None
    assert job.result_ref == str(result_id)
    # 终态清掉 stage：否则前端浮窗显示「已完成 · 正在生成」
    assert job.stage is None


def test_failed_records_error_and_code(db, make_user) -> None:
    """失败要留下 error 与 error_code，前端据此决定「重试」还是「去配置模型」。"""
    user = make_user()
    job = _job(db, user)
    jobs_service.transition(db, job, JobStatus.running.value)
    jobs_service.transition(
        db,
        job,
        JobStatus.failed.value,
        error="模型调用失败：连接超时",
        error_code="LLM_CALL_FAILED",
    )

    assert job.status == JobStatus.failed.value
    assert job.error == "模型调用失败：连接超时"
    assert job.error_code == "LLM_CALL_FAILED"
    assert job.finished_at is not None


def test_illegal_transition_succeeded_to_running(db, make_user) -> None:
    """终态不可复活：succeeded 不能再回 running。"""
    user = make_user()
    job = _job(db, user)
    jobs_service.transition(db, job, JobStatus.running.value)
    jobs_service.transition(db, job, JobStatus.succeeded.value)

    with pytest.raises(jobs_service.IllegalTransition) as exc:
        jobs_service.transition(db, job, JobStatus.running.value)
    assert "succeeded" in str(exc.value)
    assert "running" in str(exc.value)


def test_illegal_transition_queued_to_succeeded(db, make_user) -> None:
    """不能跳过 running 直接成功 —— 否则 started_at 永远为空，耗时算不出来。"""
    user = make_user()
    job = _job(db, user)

    with pytest.raises(jobs_service.IllegalTransition):
        jobs_service.transition(db, job, JobStatus.succeeded.value)


def test_illegal_transition_failed_to_succeeded(db, make_user) -> None:
    """同一个 job 不能「失败后又成功」，那是两个 job。"""
    user = make_user()
    job = _job(db, user)
    jobs_service.transition(db, job, JobStatus.running.value)
    jobs_service.transition(db, job, JobStatus.failed.value, error="x")

    with pytest.raises(jobs_service.IllegalTransition):
        jobs_service.transition(db, job, JobStatus.succeeded.value)


def test_cancel_queued_goes_straight_to_cancelled(db, make_user) -> None:
    """还没开始的任务直接取消，不需要等检查点。"""
    user = make_user()
    job = _job(db, user)

    jobs_service.request_cancel(db, job)
    assert job.status == JobStatus.cancelled.value
    assert job.finished_at is not None


def test_cancel_running_only_sets_flag(db, make_user) -> None:
    """运行中的任务点取消只置标记，**不改 status** —— 大模型调用还在跑。

    这条是「取消」语义的核心：立刻改 status 会导致「已取消但结果被写入」。
    """
    user = make_user()
    job = _job(db, user)
    jobs_service.transition(db, job, JobStatus.running.value)

    jobs_service.request_cancel(db, job)
    assert job.cancel_requested is True
    assert job.status == JobStatus.running.value  # 仍是 running


def test_check_cancelled_drives_transition(db, make_user) -> None:
    """任务在检查点看到标记后，自己把状态改成 cancelled。"""
    user = make_user()
    job = _job(db, user)
    jobs_service.transition(db, job, JobStatus.running.value)
    jobs_service.request_cancel(db, job)

    assert jobs_service.check_cancelled(db, job) is True
    assert job.status == JobStatus.cancelled.value
    assert job.finished_at is not None


def test_check_cancelled_false_without_flag(db, make_user) -> None:
    """没点取消时检查点返回 False，任务继续跑。"""
    user = make_user()
    job = _job(db, user)
    jobs_service.transition(db, job, JobStatus.running.value)

    assert jobs_service.check_cancelled(db, job) is False
    assert job.status == JobStatus.running.value


def test_cancel_race_after_success_does_not_override(db, make_user) -> None:
    """**取消竞态**：任务已成功，此时点取消不能把它覆盖成 cancelled。

    真实窗口：任务在检查点 A 之后写完结果 + transition(succeeded)，
    用户恰在这几百毫秒里点了取消。若不复查终态，`request_cancel` 会置标记，
    再被某个迟到的检查点改成 cancelled —— 前端显示「已取消」但结果存在。
    """
    user = make_user()
    job = _job(db, user)
    jobs_service.transition(db, job, JobStatus.running.value)
    jobs_service.transition(db, job, JobStatus.succeeded.value, result_ref="r-1")

    jobs_service.request_cancel(db, job)

    assert job.status == JobStatus.succeeded.value
    assert job.cancel_requested is False
    assert job.result_ref == "r-1"


def test_check_cancelled_on_terminal_returns_true_without_overwrite(db, make_user) -> None:
    """终态任务过检查点：返回 True（该退出了）但**不覆盖** status。

    有些任务在收尾阶段还会过一两次检查点。若这里无脑写 cancelled，
    会把刚写好的 succeeded 冲掉。
    """
    user = make_user()
    job = _job(db, user)
    jobs_service.transition(db, job, JobStatus.running.value)
    jobs_service.transition(db, job, JobStatus.succeeded.value, result_ref="r-2")

    assert jobs_service.check_cancelled(db, job) is True
    assert job.status == JobStatus.succeeded.value


def test_get_job_scoped_to_owner(db, make_user) -> None:
    """别人的 job 取不到 —— 否则 job id 变成存在性探针。"""
    alice = make_user(email="alice@imut.edu.cn")
    bob = make_user(email="bob@imut.edu.cn")
    job = _job(db, alice)

    assert jobs_service.get_job(db, job.id, owner=alice) is not None
    assert jobs_service.get_job(db, job.id, owner=bob) is None


def test_list_jobs_filters_and_orders(db, make_user) -> None:
    """按 kind 过滤、按时间倒序。"""
    user = make_user()
    first = _job(db, user, kind=JobKind.review.value, title="综述 1")
    second = _job(db, user, kind=JobKind.idea.value, title="方案 1")

    all_jobs = jobs_service.list_jobs(db, owner=user)
    assert [j.id for j in all_jobs] == [second.id, first.id]

    reviews = jobs_service.list_jobs(db, owner=user, kind=JobKind.review.value)
    assert [j.id for j in reviews] == [first.id]


def test_count_active_excludes_terminal(db, make_user) -> None:
    """「进行中」只数 queued + running。"""
    user = make_user()
    running = _job(db, user, title="跑着的")
    jobs_service.transition(db, running, JobStatus.running.value)
    done = _job(db, user, title="已完成的")
    jobs_service.transition(db, done, JobStatus.running.value)
    jobs_service.transition(db, done, JobStatus.succeeded.value)

    assert jobs_service.count_active(db, owner=user) == 1


def test_elapsed_seconds(db, make_user) -> None:
    """未开始为 0；运行中按 now 算；已结束按实际用时。"""
    user = make_user()
    job = _job(db, user)
    assert jobs_service.elapsed_seconds(job) == 0

    jobs_service.transition(db, job, JobStatus.running.value)
    # 已结束的任务：finished_at - started_at
    jobs_service.transition(db, job, JobStatus.succeeded.value)
    assert jobs_service.elapsed_seconds(job) >= 0


def test_elapsed_seconds_on_running_job_after_reload(db, make_user) -> None:
    """**运行中**的任务，从库里重新读回来后算耗时不能抛 TypeError。

    这条是线上 500 的回归用例（2026-12-04 实测 `GET /jobs/{id}` 直接 500）：
    SQLite 把 `DateTime(timezone=True)` 存成 ISO 字符串，读回来是 **naive**；
    而 `utcnow()` 是 **aware**。运行中的任务 `finished_at` 为空，会走到
    「aware now − naive started_at」→ TypeError。

    为什么之前的用例没抓到：它用的都是**已结束**的任务，两个时间都是从库里
    读回来的 naive，naive − naive 反而没事。必须专门断「运行中 + 重新读」。
    """
    user = make_user()
    job = _job(db, user)
    jobs_service.transition(db, job, JobStatus.running.value)

    # 模拟 API 里的读法：清掉会话身份，强制从库里重新取
    db.expire_all()
    reloaded = db.get(Job, job.id)
    assert reloaded is not None
    assert reloaded.finished_at is None

    # 不抛异常，且是个非负整数
    seconds = jobs_service.elapsed_seconds(reloaded)
    assert isinstance(seconds, int)
    assert seconds >= 0


def test_enqueue_without_commit_flushes(db, make_user) -> None:
    """commit=False 时只 flush，不提交 —— 供「同一事务里建 job 和别的行」用。"""
    user = make_user()
    job = jobs_service.enqueue(
        db, owner=user, kind=JobKind.brief.value, title="简报", commit=False
    )
    assert job.id is not None  # flush 后已有 id
    db.rollback()
    # 回滚后应当查不到
    assert db.get(Job, job.id) is None
