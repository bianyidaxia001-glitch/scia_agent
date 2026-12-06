"""论文批量生成的异步化（B2-7 / B4-15）。

## 为什么这个功能最需要 job

老实现是同步请求、前端超时 **600 秒**，而后端最坏 **819 秒**
（6 章 × 130 秒 + 余量，见 B2-21）。也就是说：**默认路径必然假失败** ——
后端还在跑，浏览器先断，用户看到「批量生成失败」，实际已经写了一部分，
再点一次又覆盖一遍。这不是体验问题，是重复烧 token + 内容被反复冲掉。

## 本文件钉的六件事

1. `?async=true` → 202，任务真的建出来；
2. 跑到终态：`succeeded`，`result_ref` 是**草稿 id**，章节正文已落库；
3. 进度**逐章递进**（B4-15：浮窗显示「3/6 章」），不是从头 0 跳到满；
4. 单章失败仍是 `succeeded`，失败明细在 `result_meta.failed`（不是 error）；
5. 取消：已完成章**保留**，job 转 cancelled，不删正文；
6. 同步模式行为不变（返回 200 + 旧结构），且同步也留 job 历史。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.job import Job, JobKind, JobStatus
from app.models.paper import PaperSection
from app.services import job_runner, paper as paper_service
from app.services.llm_json import LLMJsonError

PAPERS = "/api/v1/papers"
JOBS = "/api/v1/jobs"


@pytest.fixture
def patch_session_local(monkeypatch, session_factory):
    """后台任务用测试库会话（内存 SQLite 两条连接 = 两个库）。"""
    monkeypatch.setattr(job_runner, "SessionLocal", session_factory)
    return session_factory


@pytest.fixture
def stub_llm(monkeypatch):
    """可控桩：按调用序号返回正文，可指定某一次失败。返回调用记录。"""

    def _install(*, fail_on: int | None = None, fail_code: str = "invalid_response"):
        calls: list[int] = []

        def _stub(*, instruction, payload, schema, client=None, temperature=0.2,
                  allow_repair=True):
            calls.append(len(calls) + 1)
            if fail_on is not None and len(calls) == fail_on:
                raise LLMJsonError("模拟失败", kind=fail_code)
            return {
                "body": f"第 {len(calls)} 章正文（由桩模型生成）",
                "missing": [],
                "has_measured_data": False,
                "cited_documents": [],
            }, "stub-model"

        monkeypatch.setattr("app.services.paper.extract_structured", _stub)
        return calls

    return _install


def _draft(client, headers, title: str = "增材制造论文") -> str:
    resp = client.post(PAPERS, json={"title": title}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _sections(db, draft_id: str) -> dict[str, str]:
    rows = db.scalars(
        select(PaperSection).where(PaperSection.draft_id == uuid.UUID(draft_id))
    ).all()
    return {row.section_kind: row.content for row in rows}


class TestAsyncBatch:
    def test_returns_202_with_job(
        self, client, make_user, bearer, stub_llm, patch_session_local
    ):
        user = make_user(email="pb-202@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)
        stub_llm()

        resp = client.post(
            f"{PAPERS}/{draft_id}/generate-all?async=true",
            json={"include_sections": ["abstract"]},
            headers=headers,
        )

        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["kind"] == JobKind.paper_batch.value
        assert body["job_id"]

    def test_runs_to_success_with_draft_as_result_ref(
        self, client, db, make_user, bearer, stub_llm, patch_session_local
    ):
        """result_ref 是草稿 id：产物写在已有章节上，没有「本次生成的记录」。"""
        user = make_user(email="pb-ok@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)
        stub_llm()

        created = client.post(
            f"{PAPERS}/{draft_id}/generate-all?async=true",
            json={"include_sections": ["abstract", "introduction"]},
            headers=headers,
        )
        job = client.get(f"{JOBS}/{created.json()['job_id']}", headers=headers).json()

        assert job["status"] == JobStatus.succeeded.value
        assert job["result_ref"] == draft_id
        assert job["progress_current"] == job["progress_total"] == 2
        assert job["result_meta"]["generated"] == 2
        assert job["result_meta"]["failed"] == []

        contents = _sections(db, draft_id)
        assert contents["abstract"].startswith("第 1 章正文")
        assert contents["introduction"].startswith("第 2 章正文")

    def test_progress_advances_per_chapter(
        self, client, db, make_user, bearer, monkeypatch, patch_session_local
    ):
        """每章开始前报一次进度（B4-15）。

        只用 2 章也能看出「不是 0 → 满」：第 2 章开工时 current 必须是 1，
        文案里要带章名 —— 用户看「3/6」还需要知道在写哪一章。
        """
        user = make_user(email="pb-progress@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)
        seen: list[tuple[str, int, int]] = []

        def _stub(*, instruction, payload, schema, client=None, temperature=0.2,
                  allow_repair=True):
            # 读 job 当前进度（同一个库、另一个会话）
            job = db.scalars(select(Job).order_by(Job.created_at.desc())).first()
            if job is not None:
                seen.append((job.stage or "", job.progress_current, job.progress_total))
            return {"body": "正文", "missing": [], "has_measured_data": False,
                    "cited_documents": []}, "stub"

        monkeypatch.setattr("app.services.paper.extract_structured", _stub)

        client.post(
            f"{PAPERS}/{draft_id}/generate-all?async=true",
            json={"include_sections": ["abstract", "introduction"]},
            headers=headers,
        )

        assert len(seen) == 2, seen
        assert seen[0][1:] == (0, 2)
        assert seen[1][1:] == (1, 2)
        # 文案带章名，不是光秃秃的数字
        assert "引言" in seen[1][0]

    def test_partial_failure_is_still_succeeded_with_meta(
        self, client, db, make_user, bearer, stub_llm, patch_session_local
    ):
        """单章失败不中断：job 是 succeeded，失败明细在 result_meta。

        若把失败写进 `error`，job 会变 failed —— 前端就看不到已生成的那几章，
        用户会以为整篇白跑，于是再点一次，把好的章又覆盖一遍。
        """
        user = make_user(email="pb-partial@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)
        stub_llm(fail_on=2)

        created = client.post(
            f"{PAPERS}/{draft_id}/generate-all?async=true",
            json={"include_sections": ["abstract", "introduction", "methods"]},
            headers=headers,
        )
        job = client.get(f"{JOBS}/{created.json()['job_id']}", headers=headers).json()

        assert job["status"] == JobStatus.succeeded.value
        assert job["error"] is None
        assert job["result_meta"]["generated"] == 2
        assert [item["section_kind"] for item in job["result_meta"]["failed"]] == [
            "introduction"
        ]

        contents = _sections(db, draft_id)
        assert contents["abstract"]
        assert contents["methods"]
        # 失败的那章保持原样（空），不是写了一半
        assert contents["introduction"] == ""

    def test_llm_not_configured_fails_job(
        self, client, make_user, bearer, stub_llm, patch_session_local
    ):
        """模型没配 → job failed + 明确错误码，前端提示「去配置模型」。"""
        user = make_user(email="pb-503@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)
        stub_llm(fail_on=1, fail_code="not_configured")

        created = client.post(
            f"{PAPERS}/{draft_id}/generate-all?async=true",
            json={"include_sections": ["abstract", "introduction"]},
            headers=headers,
        )
        job = client.get(f"{JOBS}/{created.json()['job_id']}", headers=headers).json()

        assert job["status"] == JobStatus.failed.value
        assert job["error_code"] == "LLM_NOT_CONFIGURED"

    def test_job_history_visible(
        self, client, make_user, bearer, stub_llm, patch_session_local
    ):
        """`GET /jobs?kind=paper_batch` 查得到 —— B2-7 的验收条件。"""
        user = make_user(email="pb-history@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)
        stub_llm()

        client.post(
            f"{PAPERS}/{draft_id}/generate-all?async=true",
            json={"include_sections": ["abstract"]},
            headers=headers,
        )

        page = client.get(
            JOBS, params={"kind": JobKind.paper_batch.value}, headers=headers
        ).json()
        assert page["total"] == 1
        assert page["items"][0]["status"] == JobStatus.succeeded.value
        # 标题要说清是哪篇论文、几章 —— 任务历史里三行「批量生成」分不出来
        assert "增材制造论文" in page["items"][0]["title"]

    def test_other_users_draft_rejected_before_job(
        self, client, db, make_user, bearer, stub_llm, patch_session_local
    ):
        """别人的草稿：请求当场 404，**不建任务**。

        先建任务再校验归属的后果：用户会在浮窗里等 10 分钟，
        最后看到一个 404，而任务历史里还留着一条失败记录。
        """
        owner = make_user(email="pb-owner@imut.edu.cn")
        other = make_user(email="pb-other@imut.edu.cn")
        draft_id = _draft(client, bearer(owner))
        stub_llm()

        resp = client.post(
            f"{PAPERS}/{draft_id}/generate-all?async=true",
            json={"include_sections": ["abstract"]},
            headers=bearer(other),
        )

        assert resp.status_code == 404, resp.text
        assert db.scalars(select(Job)).first() is None


class TestCancel:
    def test_cancel_between_chapters_keeps_finished_ones(
        self, client, db, make_user, bearer, monkeypatch, patch_session_local
    ):
        """取消：已完成的章保留，job 转 cancelled。

        为什么保留：生成是**覆盖**动作，回滚只能靠前端快照（后端拿不到原正文）。
        硬删会留下空白章，比「少生成几章」糟得多。
        """
        user = make_user(email="pb-cancel@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)
        state = {"n": 0}

        def _stub(*, instruction, payload, schema, client=None, temperature=0.2,
                  allow_repair=True):
            state["n"] += 1
            if state["n"] == 1:
                # 第 1 章写完后点取消：第 2 章开工前的检查点会看到标记。
                # **不能在第 2 次调用里置标记** —— 那时第 2 章的检查点已经过了，
                # 第 2 章会被正常写完，取消晚一章才生效（这正是检查点的语义）。
                job = db.scalars(select(Job).order_by(Job.created_at.desc())).first()
                job.cancel_requested = True
                db.commit()
            return {"body": f"第 {state['n']} 章正文", "missing": [],
                    "has_measured_data": False, "cited_documents": []}, "stub"

        monkeypatch.setattr("app.services.paper.extract_structured", _stub)

        created = client.post(
            f"{PAPERS}/{draft_id}/generate-all?async=true",
            json={"include_sections": ["abstract", "introduction", "methods"]},
            headers=headers,
        )
        job = client.get(f"{JOBS}/{created.json()['job_id']}", headers=headers).json()

        assert job["status"] == JobStatus.cancelled.value
        contents = _sections(db, draft_id)
        # 第 1 章保住了，第 2、3 章没动
        assert contents["abstract"].startswith("第 1 章正文")
        assert contents["introduction"] == ""
        assert contents["methods"] == ""

    def test_cancel_does_not_delete_sections(
        self, client, db, make_user, bearer, monkeypatch, patch_session_local
    ):
        """取消后 `_discard_partial_result` 不能删章节（写了什么也保住了）。"""
        user = make_user(email="pb-cancel2@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)

        def _stub(*, instruction, payload, schema, client=None, temperature=0.2,
                  allow_repair=True):
            return {"body": "唯一一章", "missing": [], "has_measured_data": False,
                    "cited_documents": []}, "stub"

        monkeypatch.setattr("app.services.paper.extract_structured", _stub)
        client.post(
            f"{PAPERS}/{draft_id}/generate-all?async=true",
            json={"include_sections": ["abstract"]},
            headers=headers,
        )

        before = len(_sections(db, draft_id))
        job = db.scalars(select(Job).order_by(Job.created_at.desc())).first()
        # 模拟「刚成功就点取消」：收尾阶段的取消分支会调 _discard_partial_result
        job_runner._discard_partial_result(db, job, also_completed=True)

        assert len(_sections(db, draft_id)) == before


class TestSyncUnchanged:
    def test_sync_returns_old_shape(
        self, client, make_user, bearer, stub_llm, patch_session_local
    ):
        """同步模式仍是 200 + `{draft_id, generated, failed}`，老调用方不受影响。"""
        user = make_user(email="pb-sync@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)
        stub_llm()

        resp = client.post(
            f"{PAPERS}/{draft_id}/generate-all",
            json={"include_sections": ["abstract"]},
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["draft_id"] == draft_id
        assert len(body["generated"]) == 1
        assert body["generated"][0]["section"]["section_kind"] == "abstract"
        assert body["failed"] == []
        # 取材文献口径不能丢：批量改成异步后靠 generation_meta 回填
        assert body["generated"][0]["used_documents"] == []

    def test_sync_partial_failure_shape(
        self, client, make_user, bearer, stub_llm, patch_session_local
    ):
        """同步的「2 成 1 败」必须仍是 2 条 generated，不能把失败章报成已生成。"""
        user = make_user(email="pb-sync-partial@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)
        stub_llm(fail_on=2)

        resp = client.post(
            f"{PAPERS}/{draft_id}/generate-all",
            json={"include_sections": ["abstract", "introduction", "methods"]},
            headers=headers,
        )

        body = resp.json()
        assert len(body["generated"]) == 2
        assert [item["section_kind"] for item in body["failed"]] == ["introduction"]

    def test_sync_leaves_job_history(
        self, client, make_user, bearer, stub_llm, patch_session_local
    ):
        """同步也要留 job：否则「脚本调用」在任务历史里是隐形的。"""
        user = make_user(email="pb-sync-job@imut.edu.cn")
        headers = bearer(user)
        draft_id = _draft(client, headers)
        stub_llm()

        client.post(
            f"{PAPERS}/{draft_id}/generate-all",
            json={"include_sections": ["abstract"]},
            headers=headers,
        )

        page = client.get(
            JOBS, params={"kind": JobKind.paper_batch.value}, headers=headers
        ).json()
        assert page["total"] == 1
        assert page["items"][0]["status"] == JobStatus.succeeded.value


class TestGenerateAllCallbacks:
    """service 层回调的纯逻辑（不经 HTTP）。"""

    def test_progress_reports_each_chapter_then_total(self, db, make_user, stub_llm):
        """每章一次 + 收尾一次报满。停在 2/3 会让用户以为还有一章没跑完。"""
        from app.schemas.paper import PaperDraftCreateRequest

        user = make_user(email="pb-cb@imut.edu.cn")
        draft = paper_service.create_draft(
            db, user, PaperDraftCreateRequest(title="回调")
        )
        stub_llm()
        calls: list[tuple[str, int, int]] = []

        paper_service.generate_all(
            db,
            user,
            draft,
            kinds=["abstract", "introduction"],  # type: ignore[list-item]
            on_progress=lambda stage, cur, tot: calls.append((stage, cur, tot)),
        )

        assert [item[1:] for item in calls] == [(0, 2), (1, 2), (2, 2)]
        assert "摘要" in calls[0][0]
        assert "已完成 2 章" in calls[-1][0]

    def test_cancel_before_first_chapter_raises(self, db, make_user):
        """检查点在「每章之间」，第 0 章之前就点取消 → 一章都不写。"""
        from app.schemas.paper import PaperDraftCreateRequest

        user = make_user(email="pb-cb-cancel@imut.edu.cn")
        draft = paper_service.create_draft(
            db, user, PaperDraftCreateRequest(title="取消")
        )

        with pytest.raises(paper_service.GenerationCancelled):
            paper_service.generate_all(
                db,
                user,
                draft,
                kinds=["abstract"],  # type: ignore[list-item]
                should_cancel=lambda: True,
            )

    def test_generation_cancelled_is_business_exception(self):
        """取消信号是业务层的异常类，不是 job 层的（三层各一个，互不依赖）。"""
        assert issubclass(paper_service.GenerationCancelled, Exception)
        assert not issubclass(
            paper_service.GenerationCancelled, job_runner.JobCancelled
        )
