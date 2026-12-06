"""多智能体协作的异步化（B2-7 / B6-9）。

## 这个 kind 的特殊之处：取消也要留记录

`AgentRun` 的产物是**过程记录**（`steps`：每步哪个 Agent、耗时、错误）。
B6-9 说「多智能体唯一意义是过程可见」。所以：

- 取消时**照常落一条 run**（status=failed + error=「取消」+ 空 steps）；
- `_discard_partial_result` 对这个 kind **什么都不做**（删记录 = 抹掉过程）。

**不伪造步骤**：取消时 `run_task` 的局部 `steps` 取不出来，只能记一条最小记录。
编一串「第 1 步成功」比没有记录更糟 —— 用户会以为真的跑过。

## 本文件钉五件事

1. `?async=true` → 202 + job；
2. 跑到终态 succeeded，`result_ref` 指向真实 run，`steps` 完整；
3. 进度先由 `on_plan` 报 total（链长规划前未知），再逐步递进；
4. 取消：job cancelled + 留一条 run（error 说明第几步未开始）；
5. 未知 Agent 名当场 400，**不建任务**。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.agent import AgentRun, AgentRunStatus
from app.models.job import Job, JobKind, JobStatus
from app.services import job_runner
from app.services.agents import orchestrator

AGENTS = "/api/v1/agents"
JOBS = "/api/v1/jobs"


@pytest.fixture
def patch_session_local(monkeypatch, session_factory):
    monkeypatch.setattr(job_runner, "SessionLocal", session_factory)
    return session_factory


@pytest.fixture
def stub_execute(monkeypatch):
    """桩：让每个子 Agent 直接返回结果，不真调模型。"""

    def _install(*, fail_on: int | None = None):
        calls: list[str] = []

        def _fake(spec, db, *, actor, task, params, context):
            calls.append(spec.key if hasattr(spec, "key") else str(spec))
            if fail_on is not None and len(calls) == fail_on:
                raise RuntimeError("模拟子 Agent 失败")
            return {"answer": f"{calls[-1]} 的输出", "model": "stub-model"}

        monkeypatch.setattr("app.services.agents.registry.execute", _fake)
        return calls

    return _install


class TestAsyncPath:
    def test_returns_202(
        self, client, make_user, bearer, stub_execute, patch_session_local
    ):
        user = make_user(email="agent-202@imut.edu.cn")
        stub_execute()

        resp = client.post(
            f"{AGENTS}/run?async=true",
            json={"task": "帮我查一下激光增材制造的致密度文献", "agent": "search"},
            headers=bearer(user),
        )

        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["kind"] == JobKind.agent_chain.value
        assert body["job_id"]

    def test_succeeds_with_run_ref(
        self, client, db, make_user, bearer, stub_execute, patch_session_local
    ):
        user = make_user(email="agent-ok@imut.edu.cn")
        stub_execute()

        created = client.post(
            f"{AGENTS}/run?async=true",
            json={"task": "查文献", "agent": "search"},
            headers=bearer(user),
        )
        job = client.get(f"{JOBS}/{created.json()['job_id']}", headers=bearer(user)).json()

        assert job["status"] == JobStatus.succeeded.value
        run = db.get(AgentRun, uuid.UUID(job["result_ref"]))
        assert run is not None
        assert run.status == AgentRunStatus.succeeded.value
        # 步骤记录必须完整 —— 这是这个功能唯一的价值
        assert len(run.steps) == 1
        assert run.steps[0]["status"] == "succeeded"

    def test_plan_reports_total_before_steps(
        self, client, make_user, bearer, stub_execute, patch_session_local
    ):
        """`on_plan` 必须先报 total：链长在规划前未知，否则进度从 0/0 跳 1/2。"""
        user = make_user(email="agent-plan@imut.edu.cn")
        stub_execute()

        created = client.post(
            f"{AGENTS}/run?async=true",
            json={"task": "先检索再综述", "chain": ["search", "review"]},
            headers=bearer(user),
        )
        job = client.get(f"{JOBS}/{created.json()['job_id']}", headers=bearer(user)).json()

        assert job["status"] == JobStatus.succeeded.value
        # 两步行完，total 必须是 2（不是 0）
        assert job["progress_total"] == 2
        assert job["progress_current"] == 2

    def test_unknown_agent_400_before_job(
        self, client, db, make_user, bearer, patch_session_local
    ):
        """未知 Agent：当场 400，不建任务。

        先建任务再校验的后果：用户在浮窗里等一轮，最后看到「未知 Agent」。
        """
        user = make_user(email="agent-unknown@imut.edu.cn")

        resp = client.post(
            f"{AGENTS}/run?async=true",
            json={"task": "查文献", "agent": "no-such-agent"},
            headers=bearer(user),
        )

        assert resp.status_code == 400, resp.text
        assert resp.json()["code"] == "UNKNOWN_AGENT"
        assert db.scalars(select(Job)).first() is None

    def test_job_history(
        self, client, make_user, bearer, stub_execute, patch_session_local
    ):
        user = make_user(email="agent-history@imut.edu.cn")
        stub_execute()

        client.post(
            f"{AGENTS}/run?async=true",
            json={"task": "查文献", "agent": "search"},
            headers=bearer(user),
        )

        page = client.get(
            JOBS, params={"kind": JobKind.agent_chain.value}, headers=bearer(user)
        ).json()
        assert page["total"] == 1
        assert page["items"][0]["status"] == JobStatus.succeeded.value


class TestCancel:
    def test_cancel_leaves_run(self, db, make_user):
        """取消后必须留一条 run（过程记录不能抹）。

        这条钉的是「多智能体唯一价值是过程可见」：删掉记录，
        用户就不知道那次跑到第几步、结果在哪。
        """
        user = make_user(email="agent-cancel@imut.edu.cn")
        run = AgentRun(
            user_id=user.id,
            task="查文献",
            agent="search",
            route_reason="用户取消",
            status=AgentRunStatus.failed.value,
            steps=[],
            result=None,
            answer=None,
            error="已取消：共 2 步，第 1 步未开始",
            model=None,
            duration_ms=0,
        )
        db.add(run)
        db.commit()

        job = Job(
            owner_id=user.id,
            kind=JobKind.agent_chain.value,
            status=JobStatus.cancelled.value,
            title="多智能体协作",
            result_ref=str(run.id),
            payload={},
        )
        db.add(job)
        db.commit()

        job_runner._discard_partial_result(db, job, also_completed=True)

        kept = db.get(AgentRun, run.id)
        assert kept is not None
        assert kept.error and "取消" in kept.error

    def test_should_cancel_between_steps(self, db, make_user, stub_execute):
        """检查点在每步之间：链的第 1 步完成后取消 → 第 2 步不执行。"""
        stub_execute()
        user = make_user(email="agent-cb@imut.edu.cn")
        state = {"n": 0}

        def _should_cancel() -> bool:
            state["n"] += 1
            # 第一次问（第 0 步前）返回 False，第二次问（第 1 步前）返回 True
            return state["n"] > 1

        with pytest.raises(orchestrator.GenerationCancelled):
            orchestrator.run_task(
                db,
                actor=user,
                task="先检索再综述",
                chain=["search", "review"],
                should_cancel=_should_cancel,
            )

    def test_cancel_before_first_step_raises(self, db, make_user):
        user = make_user(email="agent-cb0@imut.edu.cn")

        with pytest.raises(orchestrator.GenerationCancelled):
            orchestrator.run_task(
                db,
                actor=user,
                task="查文献",
                agent="search",
                should_cancel=lambda: True,
            )


class TestProgressCallback:
    def test_progress_called_per_step_and_final(self, db, make_user, stub_execute):
        """每步一次 + 收尾一次报满。停在 1/2 会让用户以为还有一步没跑。"""
        stub_execute()
        user = make_user(email="agent-progress@imut.edu.cn")
        stages: list[tuple[str, int, int]] = []

        orchestrator.run_task(
            db,
            actor=user,
            task="先检索再综述",
            chain=["search", "review"],
            on_progress=lambda stage, cur, tot: stages.append((stage, cur, tot)),
        )

        assert [item[1:] for item in stages] == [(0, 2), (1, 2), (2, 2)]
        # 每步的文案带 Agent 名与步序
        assert "（1/2）" in stages[0][0]
        assert "（2/2）" in stages[1][0]
