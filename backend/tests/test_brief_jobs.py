"""简报接入 job 历史（B2-7）。

## 这个 kind 与其他五个不同：它是「同步为主」的

简报生成**不调大模型** —— 候选来自 `search_hits` 查库打分，推荐理由是规则拼的，
实测 10–80ms。所以：

- 默认路径：建 job → **当场跑完** → 返回 201 + 简报详情（前端零改动）；
- `?async=true` 也支持（口径统一），但当前没有场景需要它。

B2-7 要的是「6 个生成功能都留痕」，不是「都异步」。把异步当成目的，
会得到一个每点一次都闪一下浮窗的界面 —— 那比现在难用。

## 本文件钉五件事

1. 同步路径响应**完全不变**（201 + BriefDetail，含 items / generation_ms）；
2. 同步也留 job 历史，`GET /jobs?kind=brief` 查得到；
3. `?async=true` → 202 + job，跑完 `result_ref` 指向真实简报；
4. 候选为空仍是 **422 `NO_BRIEF_CANDIDATES`**（前端据这个码给操作指引，
   翻成 500 会变成「稍后重试」—— 而重试永远不会成功）；
5. 取消时不留「0 条草稿」。
"""

from __future__ import annotations

import uuid
import pytest
from sqlalchemy import select

from app.models.brief import Brief, BriefItem
from app.models.job import Job, JobKind, JobStatus
from app.services import job_runner

BRIEFS = "/api/v1/briefs"
JOBS = "/api/v1/jobs"


@pytest.fixture
def patch_session_local(monkeypatch, session_factory):
    """后台任务用测试库会话（内存 SQLite 两条连接 = 两个库）。"""
    monkeypatch.setattr(job_runner, "SessionLocal", session_factory)
    return session_factory


class TestSyncPathUnchanged:
    def test_returns_201_with_detail(
        self, client, make_user, bearer, seed_search_hits, patch_session_local
    ):
        """同步路径的响应体必须与改造前一致：前端在读 items / generation_ms。"""
        user = make_user(email="brief-sync@imut.edu.cn")
        group, _, hits = seed_search_hits(owner=user, count=1)

        resp = client.post(BRIEFS + "/generate", json={}, headers=bearer(user))

        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["items_count"] == 1
        assert len(body["items"]) == 1
        assert body["items"][0]["title"] == hits[0].title
        assert body["status"] == "draft"
        # 推荐理由由规则拼，必须非空且可复核
        assert body["items"][0]["recommend_reason"]
        assert isinstance(body["generation_ms"], int)

    def test_leaves_job_history(
        self, client, make_user, bearer, seed_search_hits, patch_session_local
    ):
        """同步也留 job —— 这正是 B2-7 对「快功能」的要求。"""
        user = make_user(email="brief-job@imut.edu.cn")
        seed_search_hits(owner=user, count=1)

        created = client.post(BRIEFS + "/generate", json={}, headers=bearer(user))
        brief_id = created.json()["id"]

        page = client.get(JOBS, params={"kind": JobKind.brief.value}, headers=bearer(user))
        assert page.status_code == 200, page.text
        items = page.json()["items"]
        assert len(items) == 1
        assert items[0]["status"] == JobStatus.succeeded.value
        assert items[0]["result_ref"] == brief_id
        # 进度必须收满（停在 1/2 会让浮窗显示「正在写入」而任务已结束）
        assert items[0]["progress_current"] == items[0]["progress_total"] == 2

    def test_no_candidates_still_422(
        self, client, make_user, bearer, patch_session_local
    ):
        """没有候选命中 → 422 + 原文案。

        状态码不能翻错：前端凭 `NO_BRIEF_CANDIDATES` 给出
        「先执行检索，或放宽最低相关性得分/时间范围」—— 变成 500 就只剩
        「服务器错误，请稍后重试」，而这条永远不会成功。
        """
        user = make_user(email="brief-empty@imut.edu.cn")

        resp = client.post(BRIEFS + "/generate", json={}, headers=bearer(user))

        assert resp.status_code == 422, resp.text
        body = resp.json()
        assert body["code"] == "NO_BRIEF_CANDIDATES"
        assert "时间窗内没有符合条件的新命中" in body["message"]
        # 失败也要留痕（否则「我试过没成功」查不到）
        page = client.get(JOBS, params={"kind": JobKind.brief.value}, headers=bearer(user)).json()
        assert page["items"][0]["status"] == JobStatus.failed.value
        assert page["items"][0]["error_code"] == "NO_BRIEF_CANDIDATES"

    def test_unknown_group_404_before_job(
        self, client, db, make_user, bearer, patch_session_local
    ):
        """别人的 / 不存在的关键词组：当场 404，**不建任务**。"""
        user = make_user(email="brief-group@imut.edu.cn")

        resp = client.post(
            BRIEFS + "/generate",
            json={"group_id": str(uuid.uuid4())},
            headers=bearer(user),
        )

        assert resp.status_code == 404, resp.text
        assert db.scalars(select(Job)).first() is None


class TestAsyncPath:
    def test_returns_202_and_succeeds(
        self, client, db, make_user, bearer, seed_search_hits, patch_session_local
    ):
        """`?async=true` 走 202，跑完 result_ref 指向真实简报。

        这条路目前没有前端在用（简报不慢），但口径与其他 5 个 kind 一致 ——
        将来做「批量生成周报」时不必再改接口。
        """
        user = make_user(email="brief-async@imut.edu.cn")
        seed_search_hits(owner=user, count=1)

        created = client.post(
            BRIEFS + "/generate?async=true", json={}, headers=bearer(user)
        )
        assert created.status_code == 202, created.text
        job_id = created.json()["job_id"]

        job = client.get(f"{JOBS}/{job_id}", headers=bearer(user)).json()
        assert job["status"] == JobStatus.succeeded.value
        brief = db.get(Brief, uuid.UUID(job["result_ref"]))
        assert brief is not None
        assert brief.owner_id == user.id
        assert brief.items_count == 1

    def test_async_failure_records_code(
        self, client, make_user, bearer, patch_session_local
    ):
        """异步下没有候选：202 已返回，错误只能落在 job 里。"""
        user = make_user(email="brief-async-422@imut.edu.cn")

        created = client.post(
            BRIEFS + "/generate?async=true", json={}, headers=bearer(user)
        )
        job = client.get(f"{JOBS}/{created.json()['job_id']}", headers=bearer(user)).json()

        assert job["status"] == JobStatus.failed.value
        assert job["error_code"] == "NO_BRIEF_CANDIDATES"


class TestDiscardPartial:
    def test_cancel_removes_draft_brief(self, db, make_user):
        """取消时不留「0 条草稿」：用户没拿到结果，列表里就不该多一条。

        与综述同一口径（那一处会留一条永不变的「生成中」，用户在列表里
        既点不开也删不掉 —— 参考 B2-6 踩过的坑）。
        """
        from app.models.user import User

        user = make_user(email="brief-discard@imut.edu.cn")
        brief = Brief(
            title="半成品简报",
            period="manual",
            status="draft",
            owner_id=user.id,
            items_count=0,
        )
        db.add(brief)
        db.commit()

        job = Job(
            owner_id=user.id,
            kind=JobKind.brief.value,
            status=JobStatus.cancelled.value,
            title="生成文献简报",
            result_ref=str(brief.id),
            payload={},
        )
        db.add(job)
        db.commit()

        job_runner._discard_partial_result(db, job, also_completed=True)

        assert db.get(Brief, brief.id) is None
        assert db.scalars(select(BriefItem)).all() == []
        assert db.get(User, user.id) is not None  # 用户不受影响

    def test_discard_ignores_missing_result(self, db, make_user):
        """result_ref 指向已删除的简报时不抛异常（幂等）。"""
        user = make_user(email="brief-discard2@imut.edu.cn")
        job = Job(
            owner_id=user.id,
            kind=JobKind.brief.value,
            status=JobStatus.cancelled.value,
            title="生成文献简报",
            result_ref=str(uuid.uuid4()),
            payload={},
        )
        db.add(job)
        db.commit()

        job_runner._discard_partial_result(db, job, also_completed=True)  # 不抛即通过


class TestHandler:
    def test_progress_reaches_total(self, db, make_user, seed_search_hits):
        """两阶段都报满：0/2 → 1/2 → 2/2。"""
        from app.services import briefing

        user = make_user(email="brief-progress@imut.edu.cn")
        group, _, _hits = seed_search_hits(owner=user, count=1)
        calls: list[tuple[str, int, int]] = []

        briefing.generate_brief(
            db,
            actor=user,
            group=group,
            on_progress=lambda stage, cur, tot: calls.append((stage, cur, tot)),
        )

        assert [item[1:] for item in calls] == [(0, 2), (1, 2), (2, 2)]
        assert "筛选" in calls[0][0]
        assert "已生成 1 条" in calls[-1][0]
