"""研究方案（IDR / Idea）的异步化（B2-7）。

## 为什么 IDEA 需要 job，而且失败语义与综述**相反**

- 需要：单次大模型调用 + 确定性评分，40–90 秒。同步等这段时间里刷新，
  `Idea` 行已经建出来了（`_fail` 要往里写原因），但 `summary` 永远是空 ——
  用户在列表里看到一条「研究方案：xxx」，点开什么都没有。
- 相反：`ideas._fail` **有意保留**失败行（status=archived + error=原因）。
  综述失败是删行，IDEA 失败是留行，因为「上次为什么没生成出来」是要给人看的。
  所以 `_discard_partial_result` 的 idea 分支只在**取消**时删，失败时不动。

## 本文件钉六件事

1. `?async=true` → 202 + job；
2. 跑到终态 succeeded，`result_ref` 指向真实 Idea；
3. 进度 3 阶段递进（0/3 → 1/3 → 2/3 → 3/3），文案带阶段名；
4. 失败：job 记 `MODEL_NOT_CONFIGURED`，**Idea 行保留**（archived + error）；
5. 取消：半成品 Idea 被删，不留「空白方案」；
6. 同步路径行为不变（201 + IdeaPublic）。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.idea import Idea, IdeaStatus
from app.models.job import Job, JobKind, JobStatus
from app.services import job_runner
from app.services.llm import LLMError

IDEAS = "/api/v1/ideas"
JOBS = "/api/v1/jobs"


@pytest.fixture
def patch_session_local(monkeypatch, session_factory):
    monkeypatch.setattr(job_runner, "SessionLocal", session_factory)
    return session_factory


@pytest.fixture
def stub_chat_json(monkeypatch):
    """桩模型：返回一份结构合法的 IDEA JSON。`fail_with` 可指定失败方式。"""

    def _install(*, fail_with: str | None = None):
        calls: list[int] = []

        def _stub(*, system, user, client=None, temperature=0.2, max_tokens=3000):
            calls.append(len(calls) + 1)
            if fail_with is not None:
                raise LLMError("模拟失败", kind=fail_with)
            return {
                "title": "基于原位监测的致密度闭环调控",
                "summary": "用熔池辐射信号反推致密度并闭环调参。",
                "problem": "现有工艺窗口靠试错。",
                "method": "高速摄像 + 回归模型。",
                "innovation": "把监测信号接进参数决策。",
                "feasibility": "实验室已有高速摄像。",
                "resources": "需 20 组试样。",
                "risks": "信号噪声。",
                "category": "工艺优化",
                "tags": ["原位监测", "致密度"],
                "related_citation_keys": ["K1"],
            }, "stub-model"

        monkeypatch.setattr("app.services.ideas.chat_json", _stub)
        return calls

    return _install


def _draft(client, headers, topic: str = "激光增材制造致密度") -> str:
    """建一条能生成的 IDEA（同步路径，用于「不变量」部分）。"""
    resp = client.post(IDEAS, json={"topic": topic, "max_chunks": 3}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


class TestAsyncPath:
    def test_returns_202(
        self, client, make_user, bearer, make_document, stub_chat_json, patch_session_local
    ):
        user = make_user(email="idea-202@imut.edu.cn")
        make_document(owner=user)
        stub_chat_json()

        resp = client.post(
            f"{IDEAS}?async=true",
            json={"topic": "激光增材制造致密度", "max_chunks": 3},
            headers=bearer(user),
        )

        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["kind"] == JobKind.idea.value
        assert "激光增材制造致密度" in body["title"]

    def test_succeeds_with_idea_ref(
        self, client, db, make_user, bearer, make_document, stub_chat_json,
        patch_session_local,
    ):
        user = make_user(email="idea-async-ok@imut.edu.cn")
        make_document(owner=user)
        stub_chat_json()

        created = client.post(
            f"{IDEAS}?async=true",
            json={"topic": "激光增材制造致密度", "max_chunks": 3},
            headers=bearer(user),
        )
        job = client.get(f"{JOBS}/{created.json()['job_id']}", headers=bearer(user)).json()

        assert job["status"] == JobStatus.succeeded.value
        assert job["progress_current"] == job["progress_total"] == 3
        idea = db.get(Idea, uuid.UUID(job["result_ref"]))
        assert idea is not None
        assert idea.summary
        assert idea.status == IdeaStatus.draft.value

    def test_progress_has_three_stages(
        self, client, make_user, bearer, make_document, monkeypatch, patch_session_local
    ):
        """3 阶段都要报，且文案不同 —— 只报「1/3」不报阶段名，用户不知道在等什么。"""
        user = make_user(email="idea-progress@imut.edu.cn")
        make_document(owner=user)
        seen: list[str] = []

        def _stub(*, system, user, client=None, temperature=0.2, max_tokens=3000):
            # 模型调用这一步的进度已经至少报过一次
            return {
                "title": "t", "summary": "s", "problem": "p", "method": "m",
                "innovation": "i", "feasibility": "f", "resources": "r", "risks": "k",
                "category": "c", "tags": [], "related_citation_keys": [],
            }, "stub"

        monkeypatch.setattr("app.services.ideas.chat_json", _stub)

        from app.services import ideas as ideas_service

        original = ideas_service.generate_idea

        def _spy(*args, **kwargs):
            kwargs["on_progress"] = lambda stage, cur, tot: seen.append(f"{stage}|{cur}/{tot}")
            return original(*args, **kwargs)

        monkeypatch.setattr("app.services.job_runner.ideas_service.generate_idea", _spy)

        client.post(
            f"{IDEAS}?async=true",
            json={"topic": "激光增材制造致密度", "max_chunks": 3},
            headers=bearer(user),
        )

        assert len(seen) == 4, seen
        assert seen[0].endswith("|0/3")
        assert seen[1].endswith("|1/3")
        assert seen[2].endswith("|2/3")
        assert seen[3].endswith("|3/3")
        # 三个阶段的名字互不相同
        assert len({item.split("|")[0] for item in seen[:3]}) == 3

    def test_job_history(
        self, client, make_user, bearer, make_document, stub_chat_json, patch_session_local
    ):
        user = make_user(email="idea-history@imut.edu.cn")
        make_document(owner=user)
        stub_chat_json()

        client.post(
            f"{IDEAS}?async=true",
            json={"topic": "激光增材制造致密度", "max_chunks": 3},
            headers=bearer(user),
        )

        page = client.get(JOBS, params={"kind": JobKind.idea.value}, headers=bearer(user)).json()
        assert page["total"] == 1
        assert page["items"][0]["status"] == JobStatus.succeeded.value


class TestFailureKeepsRow:
    def test_model_not_configured_keeps_archived_row(
        self, client, db, make_user, bearer, make_document, stub_chat_json,
        patch_session_local,
    ):
        """模型没配：job failed + Idea 行**保留**（archived + error）。

        这条是本 kind 与综述最重要的一处差异。删行会让用户下次打开列表
        什么都看不到，也就想不起来「我上次试过、是因为没配模型」。
        """
        user = make_user(email="idea-503@imut.edu.cn")
        make_document(owner=user)
        stub_chat_json(fail_with="not_configured")

        created = client.post(
            f"{IDEAS}?async=true",
            json={"topic": "激光增材制造致密度", "max_chunks": 3},
            headers=bearer(user),
        )
        job = client.get(f"{JOBS}/{created.json()['job_id']}", headers=bearer(user)).json()

        assert job["status"] == JobStatus.failed.value
        assert job["error_code"] == "MODEL_NOT_CONFIGURED"

        rows = db.scalars(select(Idea)).all()
        assert len(rows) == 1
        assert rows[0].status == IdeaStatus.archived.value
        assert rows[0].error

    def test_sync_failure_status_unchanged(
        self, client, make_user, bearer, make_document, stub_chat_json, patch_session_local
    ):
        """同步模式的 422 与错误码必须与改造前一致。"""
        user = make_user(email="idea-sync-422@imut.edu.cn")
        make_document(owner=user)
        stub_chat_json(fail_with="not_configured")

        resp = client.post(
            IDEAS,
            json={"topic": "激光增材制造致密度", "max_chunks": 3},
            headers=bearer(user),
        )

        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == "MODEL_NOT_CONFIGURED"


class TestCancel:
    def test_cancel_removes_blank_idea(self, db, make_user):
        """取消时删半成品：不留一条点开是空的「研究方案」。"""
        user = make_user(email="idea-cancel@imut.edu.cn")
        idea = Idea(
            title="研究方案：激光增材制造致密度",
            owner_id=user.id,
            tags=[],
            tags_text="",
            related_docs=[],
        )
        db.add(idea)
        db.commit()

        job = Job(
            owner_id=user.id,
            kind=JobKind.idea.value,
            status=JobStatus.cancelled.value,
            title="生成研究方案",
            result_ref=str(idea.id),
            payload={},
        )
        db.add(job)
        db.commit()

        job_runner._discard_partial_result(db, job, also_completed=True)

        assert db.get(Idea, idea.id) is None

    def test_failure_does_not_remove_row(self, db, make_user):
        """**失败分支不删** —— 与其它 kind 相反，理由见模块 docstring。"""
        user = make_user(email="idea-keep@imut.edu.cn")
        idea = Idea(
            title="研究方案：失败但保留",
            owner_id=user.id,
            tags=[],
            tags_text="",
            related_docs=[],
            status=IdeaStatus.archived.value,
            error="模型未配置",
        )
        db.add(idea)
        db.commit()

        job = Job(
            owner_id=user.id,
            kind=JobKind.idea.value,
            status=JobStatus.failed.value,
            title="生成研究方案",
            result_ref=str(idea.id),
            payload={},
        )
        db.add(job)
        db.commit()

        job_runner._discard_partial_result(db, job, also_completed=False)

        assert db.get(Idea, idea.id) is not None

    def test_cancel_between_stages_raises(self, db, make_user, make_document):
        """检查点在「阶段之间」：素材备齐后立刻取消 → 不调模型。"""
        from app.services import ideas as ideas_service

        user = make_user(email="idea-cb-cancel@imut.edu.cn")
        make_document(owner=user)

        with pytest.raises(ideas_service.GenerationCancelled):
            ideas_service.generate_idea(
                db,
                actor=user,
                topic="激光增材制造致密度",
                max_chunks=3,
                should_cancel=lambda: True,
            )

    def test_no_idea_created_when_cancelled_before_model(self, db, make_user, make_document):
        """第一阶段就取消 → 库里不该有 Idea 行（检查点在建行之前）。"""
        from app.services import ideas as ideas_service

        user = make_user(email="idea-cb-clean@imut.edu.cn")
        make_document(owner=user)

        with pytest.raises(ideas_service.GenerationCancelled):
            ideas_service.generate_idea(
                db,
                actor=user,
                topic="激光增材制造致密度",
                max_chunks=3,
                should_cancel=lambda: True,
            )

        assert db.scalars(select(Idea)).all() == []
