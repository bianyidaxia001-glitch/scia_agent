"""组会讲解稿版本（B5-25）与异步化（B2-7）。

## 为什么单开一个文件

`test_achievement_api.py::TestScript` 守的是**稿子内容**的三条承诺
（不写空话、不喂实现细节、时长口径）。本文件守的是**版本**：

1. 生成 3 次 → 3 行并存，换一版不覆盖上一版；
2. 列表不含正文（点开才取全文），详情/删除只对本人可见；
3. 三种失败（无素材 / 未配置模型 / 网络）都**不落空行**；
4. 异步模式 202 + job，跑完 `result_ref` 指向那一版，且 `GET /jobs?kind=` 查得到。

第 4 条是本项的真正目的：讲解稿此前是**同步 120 秒**的请求，而后端最坏
360 秒（B2-21 记的真错配）。接进 job 之后「假失败」才从根上消失。

## 为什么不让测试自己 sleep 等后台任务

TestClient 会把 `BackgroundTasks` 跑完才返回响应（Starlette 行为）。
这不是测试技巧 —— 它正好说明同步与异步跑的是同一段 handler 代码。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.achievement_script import AchievementScript
from app.models.job import Job, JobKind, JobStatus
from app.services import job_runner

SCRIPT = "/api/v1/achievements/script"
SCRIPTS = "/api/v1/achievements/scripts"
JOBS = "/api/v1/jobs"
PROJECTS = "/api/v1/library/projects"
ACHIEVEMENTS = "/api/v1/achievements"


@pytest.fixture
def patch_session_local(monkeypatch, session_factory):
    """让后台任务用测试库会话（同 test_jobs_api.py 的理由：内存库两条连接是两个库）。"""
    monkeypatch.setattr(job_runner, "SessionLocal", session_factory)
    return session_factory


def _stub(monkeypatch, *, script: str = "这一版讲工艺窗口的确定过程。", highlights=None, opening=""):
    """桩模型：返回固定稿子，并记录被调用次数。"""
    from app.services import achievement_script

    calls = {"n": 0}

    def _fake(**kwargs):
        calls["n"] += 1
        return {
            "script": script,
            "highlights": highlights or ["工艺窗口"],
            "opening": opening,
        }, "stub-model"

    monkeypatch.setattr(achievement_script, "extract_structured", _fake)
    return calls


def _add_achievement(client, headers, title: str = "LPBF 致密度试验") -> str:
    resp = client.post(
        ACHIEVEMENTS,
        json={"kind": "experiment", "title": title, "description": "99.2% 致密度"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _project(client, headers, name: str = "激光增材制造") -> str:
    resp = client.post(PROJECTS, headers=headers, json={"name": name})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _count(db) -> int:
    from sqlalchemy import func, select

    return db.scalar(select(func.count()).select_from(AchievementScript)) or 0


# ---------------------------------------------------------------------------
# 版本并存 / 列表 / 详情 / 删除
# ---------------------------------------------------------------------------


class TestVersioning:
    def test_three_versions_coexist(self, client, db, make_user, bearer, monkeypatch):
        """生成 3 次 = 3 行。这是 B5-25 的核心诉求：换一版不能覆盖上一版。"""
        user = make_user(email="script-3@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)

        ids: list[str] = []
        for text in ("第一版稿子", "第二版稿子", "第三版稿子"):
            _stub(monkeypatch, script=text)
            resp = client.post(SCRIPT, json={}, headers=headers)
            assert resp.status_code == 201, resp.text
            ids.append(resp.json()["id"])

        assert len(set(ids)) == 3
        assert _count(db) == 3

        listed = client.get(SCRIPTS, headers=headers)
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["total"] == 3
        assert {item["id"] for item in body["items"]} == set(ids)

    def test_list_ordered_newest_first(self, client, db, make_user, bearer):
        """列表按创建时间倒序 —— 用户找的是「刚才那一版」。

        直接插库而不是发 3 次请求：同一秒内生成时 `created_at` 可能落在
        同一微秒，靠接口排序会变成「碰运气」。这里显式拉开时间。
        """
        user = make_user(email="script-order@imut.edu.cn")
        base = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
        for index, label in enumerate(("旧", "中", "新")):
            db.add(
                AchievementScript(
                    owner_id=user.id,
                    title=f"{label}版",
                    script="稿子",
                    created_at=base + timedelta(minutes=index),
                )
            )
        db.commit()

        body = client.get(SCRIPTS, headers=bearer(user)).json()
        assert [item["title"] for item in body["items"]] == ["新版", "中版", "旧版"]

    def test_list_excludes_script_body(self, client, make_user, bearer, monkeypatch):
        """列表不带正文：选版本只需要标题与统计，正文按需取。

        多带 600 字 × 20 条的正文，用户打开历史面板要多等一截 ——
        而这一屏根本显示不下正文。
        """
        user = make_user(email="script-nobody@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)
        _stub(monkeypatch, script="很长的正文" * 50)
        client.post(SCRIPT, json={}, headers=headers)

        item = client.get(SCRIPTS, headers=headers).json()["items"][0]
        assert "script" not in item
        assert item["char_count"] > 0

    def test_detail_returns_full_text(self, client, make_user, bearer, monkeypatch):
        user = make_user(email="script-detail@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)
        _stub(monkeypatch, script="第一段。\n第二段。", highlights=["工艺窗口", "下一步"])
        created = client.post(SCRIPT, json={}, headers=headers).json()

        resp = client.get(f"{SCRIPTS}/{created['id']}", headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["script"] == "第一段。\n第二段。"
        assert body["highlights"] == ["工艺窗口", "下一步"]
        assert body["disclaimer"], "免责标注必须跟着详情一起返回"

    def test_delete_removes_only_that_version(
        self, client, db, make_user, bearer, monkeypatch
    ):
        """删一版不能连带删别的版本。"""
        user = make_user(email="script-del@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)

        ids = []
        for text in ("留着的一版", "要删的一版"):
            _stub(monkeypatch, script=text)
            ids.append(client.post(SCRIPT, json={}, headers=headers).json()["id"])

        resp = client.delete(f"{SCRIPTS}/{ids[1]}", headers=headers)
        assert resp.status_code == 204, resp.text
        assert _count(db) == 1
        assert db.get(AchievementScript, uuid.UUID(ids[0])) is not None

    def test_cannot_touch_other_users_version(
        self, client, make_user, bearer, monkeypatch
    ):
        """别人的版本：详情 404、删除 404。不做存在性探针。"""
        owner = make_user(email="script-owner@imut.edu.cn")
        other = make_user(email="script-other@imut.edu.cn")
        _add_achievement(client, bearer(owner))
        _stub(monkeypatch)
        created = client.post(SCRIPT, json={}, headers=bearer(owner)).json()

        assert (
            client.get(f"{SCRIPTS}/{created['id']}", headers=bearer(other)).status_code
            == 404
        )
        assert (
            client.delete(f"{SCRIPTS}/{created['id']}", headers=bearer(other)).status_code
            == 404
        )

    def test_admin_can_read_but_that_is_fine(self, client, db, make_user, bearer, monkeypatch):
        """管理员可见全校稿子（与综述同一口径）—— 固定住，避免以后误改成只本人。"""
        from app.models.user import UserRole

        author = make_user(email="script-author@imut.edu.cn")
        admin = make_user(email="script-admin@imut.edu.cn", role=UserRole.admin)
        _add_achievement(client, bearer(author))
        _stub(monkeypatch)
        created = client.post(SCRIPT, json={}, headers=bearer(author)).json()

        assert (
            client.get(f"{SCRIPTS}/{created['id']}", headers=bearer(admin)).status_code
            == 200
        )


# ---------------------------------------------------------------------------
# 课题归属
# ---------------------------------------------------------------------------


class TestProjectScope:
    def test_generated_script_keeps_project_id(
        self, client, make_user, bearer, monkeypatch
    ):
        """生成时带 project_id → 落到该课题下，列表能按课题筛出来。

        这条守的是「生成了但切课题后看不见」：前端生成时会带当前课题，
        后端若把 project_id 丢掉，用户在课题视图里就找不到刚生成的稿子。
        """
        user = make_user(email="script-proj@imut.edu.cn")
        headers = bearer(user)
        pid = _project(client, headers)
        _add_achievement(client, headers)
        _stub(monkeypatch)

        created = client.post(SCRIPT, json={"project_id": pid}, headers=headers)
        assert created.status_code == 201, created.text
        assert created.json()["project_id"] == pid

        in_project = client.get(SCRIPTS, params={"project_id": pid}, headers=headers).json()
        assert in_project["total"] == 1

        uncategorized = client.get(
            SCRIPTS, params={"uncategorized": True}, headers=headers
        ).json()
        assert uncategorized["total"] == 0

    def test_uncategorized_scripts_visible(self, client, make_user, bearer, monkeypatch):
        user = make_user(email="script-uncat@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)
        _stub(monkeypatch)
        client.post(SCRIPT, json={}, headers=headers)

        body = client.get(SCRIPTS, params={"uncategorized": True}, headers=headers).json()
        assert body["total"] == 1

    def test_conflicting_filter_400(self, client, make_user, bearer):
        """project_id 与 uncategorized 同时给 → 400（与 5 个 list 接口同一口径）。"""
        user = make_user(email="script-conflict@imut.edu.cn")
        resp = client.get(
            SCRIPTS,
            params={"project_id": str(uuid.uuid4()), "uncategorized": True},
            headers=bearer(user),
        )
        assert resp.status_code == 400, resp.text

    def test_delete_project_moves_scripts_to_uncategorized(
        self, client, make_user, bearer, monkeypatch
    ):
        """删课题 → 稿子退回未分类，不能变成孤儿（挂在已不存在的 project_id 上）。"""
        user = make_user(email="script-delproj@imut.edu.cn")
        headers = bearer(user)
        pid = _project(client, headers)
        _add_achievement(client, headers)
        _stub(monkeypatch)
        created = client.post(SCRIPT, json={"project_id": pid}, headers=headers).json()

        resp = client.delete(f"{PROJECTS}/{pid}", headers=headers)
        assert resp.status_code == 200, resp.text
        # 明细里能看到讲解稿也被退回（前端据此提示「N 版稿子退回未分类」）
        assert resp.json()["uncategorized"]["achievement_scripts"] == 1

        detail = client.get(f"{SCRIPTS}/{created['id']}", headers=headers).json()
        assert detail["project_id"] is None


# ---------------------------------------------------------------------------
# 异步任务（B2-7）
# ---------------------------------------------------------------------------


class TestAsyncJob:
    def test_async_returns_202_with_job(
        self, client, make_user, bearer, monkeypatch, patch_session_local
    ):
        user = make_user(email="script-async@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)
        _stub(monkeypatch)

        resp = client.post(f"{SCRIPT}?async=true", json={}, headers=headers)

        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["kind"] == JobKind.achievement_script.value
        assert body["job_id"]

    def test_async_job_succeeds_with_script_ref(
        self, client, db, make_user, bearer, monkeypatch, patch_session_local
    ):
        """跑完后 job 是 succeeded，result_ref 指向真实的一版稿子。"""
        user = make_user(email="script-async-ok@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)
        _stub(monkeypatch)

        created = client.post(f"{SCRIPT}?async=true", json={}, headers=headers)
        job_id = created.json()["job_id"]

        polled = client.get(f"{JOBS}/{job_id}", headers=headers)
        assert polled.status_code == 200, polled.text
        job = polled.json()
        assert job["status"] == JobStatus.succeeded.value
        assert job["progress_current"] == job["progress_total"] == 3
        assert job["result_ref"]

        row = db.get(AchievementScript, uuid.UUID(job["result_ref"]))
        assert row is not None
        assert row.owner_id == user.id

    def test_job_history_by_kind(
        self, client, make_user, bearer, monkeypatch, patch_session_local
    ):
        """`GET /jobs?kind=achievement_script` 能查到历史 —— B2-7 的验收条件。

        同步模式也必须留 job：否则「脚本调用」这条链路在任务历史里是隐形的，
        用户排查「我到底生成过没有」就无从查起。
        """
        user = make_user(email="script-history@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)
        _stub(monkeypatch)

        client.post(SCRIPT, json={}, headers=headers)  # 同步
        client.post(f"{SCRIPT}?async=true", json={}, headers=headers)  # 异步

        page = client.get(
            JOBS,
            params={"kind": JobKind.achievement_script.value},
            headers=headers,
        )
        assert page.status_code == 200, page.text
        items = page.json()["items"]
        assert len(items) == 2
        assert {item["status"] for item in items} == {JobStatus.succeeded.value}

    def test_async_failure_records_error_code(
        self, client, make_user, bearer, monkeypatch, patch_session_local
    ):
        """异步模式下模型未配置：202 已经返回，错误只能落在 job 里。

        前端据此显示「去配置模型」而不是「重试」。
        """
        from app.services.llm_json import LLMJsonError

        user = make_user(email="script-async-503@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)

        def _raise(**kwargs):
            raise LLMJsonError("未配置大模型", kind="not_configured")

        monkeypatch.setattr("app.services.achievement_script.extract_structured", _raise)

        created = client.post(f"{SCRIPT}?async=true", json={}, headers=headers)
        job = client.get(f"{JOBS}/{created.json()['job_id']}", headers=headers).json()

        assert job["status"] == JobStatus.failed.value
        assert job["error_code"] == "MODEL_NOT_CONFIGURED"
        assert job["error"]


# ---------------------------------------------------------------------------
# 失败时不落空行
# ---------------------------------------------------------------------------


class TestFailuresLeaveNoRow:
    def test_no_achievement_400_and_no_row(
        self, client, db, make_user, bearer, monkeypatch
    ):
        """一项成果都没有 → 400，不调模型，不落行。

        落一行空稿子比报错更糟：用户下次打开历史，看到一条点开是空白的记录。
        """
        user = make_user(email="script-empty@imut.edu.cn")
        calls = _stub(monkeypatch)

        resp = client.post(SCRIPT, json={}, headers=bearer(user))

        assert resp.status_code == 400, resp.text
        assert calls["n"] == 0, "没有素材时不该调用模型"
        assert _count(db) == 0

    def test_model_not_configured_503_and_no_row(
        self, client, db, make_user, bearer, monkeypatch
    ):
        from app.services.llm_json import LLMJsonError

        user = make_user(email="script-503@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)

        def _raise(**kwargs):
            raise LLMJsonError("未配置大模型", kind="not_configured")

        monkeypatch.setattr("app.services.achievement_script.extract_structured", _raise)

        resp = client.post(SCRIPT, json={}, headers=headers)

        assert resp.status_code == 503, resp.text
        assert resp.json()["code"] == "MODEL_NOT_CONFIGURED"
        assert _count(db) == 0

    def test_empty_model_output_does_not_save(
        self, client, db, make_user, bearer, monkeypatch
    ):
        """模型返回空稿子 → 502，不落行（空稿比报错更难发现）。"""
        user = make_user(email="script-blank@imut.edu.cn")
        headers = bearer(user)
        _add_achievement(client, headers)
        _stub(monkeypatch, script="   ")

        resp = client.post(SCRIPT, json={}, headers=headers)

        assert resp.status_code == 502, resp.text
        assert _count(db) == 0
