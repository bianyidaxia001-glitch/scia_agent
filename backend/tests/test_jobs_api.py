"""异步任务接口与 runner（B2-6）。

## 测什么、为什么

1. **202 + job_id**：`?async=true` 必须立刻返回，且任务真的被建出来。
2. **轮询能看到终态**：跑完后 `GET /jobs/{id}` 是 succeeded 且 `result_ref` 指向综述。
3. **跨请求可见**：只用一个 client 发两次请求（模拟「关掉页面再回来」），
   任务状态还在 —— 这是本项要解决的核心问题。
4. **取消不写半成品**：running 中取消 → 综述那条空壳被删掉。
5. **服务重启扫尾**：`reap_orphans` 把 running 标成 failed，不留永久转圈。

## 为什么要把 SessionLocal 换成测试工厂

测试库是 `sqlite:///:memory:` + 依赖覆盖注入的 sessionmaker。`SessionLocal()`
会新开一条连接 —— 对内存 SQLite 来说那是**另一个空库**，任务一查就「不存在」。
所以异步路径的用例必须 monkeypatch `job_runner.SessionLocal`。
这不是测试技巧，是在暴露一个真实事实：**后台任务与请求不用同一个会话**。
"""

import re
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.models.job import Job, JobKind, JobStatus
from app.models.review import Review
from app.services import job_runner

REVIEWS = "/api/v1/reviews"
JOBS = "/api/v1/jobs"


@pytest.fixture
def small_chunks(monkeypatch):
    """把分块尺寸调小，使测试文献产生多个片段（与 test_review.py 同一套做法）。

    不 import 那边的 fixture 是因为 pytest 的 fixture 不跨模块复用；
    两边各写一份看起来重复，但**参数值就是契约**，共享反而会让改一处影响两处。
    """
    settings = get_settings()
    monkeypatch.setattr(settings, "CHUNK_SIZE", 140)
    monkeypatch.setattr(settings, "CHUNK_OVERLAP", 20)
    return settings


@pytest.fixture
def llm_stub(monkeypatch):
    """桩模型：从提示词里读引用编号，基于被引用片段写作（复制自 test_review.py）。

    只保留本文件要用的能力（正常产出），不搬 invalid_key 等边界分支 ——
    那些在 test_review.py 里已经覆盖，搬过来只会让两处慢慢分叉。
    """

    def _block_text(user_prompt: str, key: str) -> str:
        pattern = rf"\[{key}\][^\n]*\n正文片段：(.+?)(?:\n\n|\Z)"
        match = re.search(pattern, user_prompt, re.S)
        return (match.group(1) if match else "").strip()

    def _install(*, sections: int = 2):
        def _stub(*, system, user, client=None, temperature=0.2, max_tokens=3000):  # noqa: ANN001, ANN202
            # 抽取表（B4-1）与分节撰写（B4-4）走同一个 chat_json，按提示词特征分流
            if "信息抽取" in system:
                rows = []
                for line in user.splitlines():
                    match = re.match(r"^(\d+)\. .*?可用编号：(.+)$", line)
                    if not match:
                        continue
                    found = re.findall(r"K\d+", match.group(2))
                    rows.append(
                        {
                            "document": int(match.group(1)),
                            "cells": {
                                "方法": f"激光粉末床熔融 [{found[0]}]",
                                "样本": "资料不足",
                                "结论": f"致密度随能量密度上升 [{found[0]}]",
                                "局限": "资料不足",
                            },
                        }
                    )
                return {"rows": rows}, "stub-model"
            if "只写一节" in system:
                keys = sorted(
                    set(re.findall(r"\[(K\d+)\]", user)), key=lambda item: int(item[1:])
                )
                if not keys:
                    return (
                        {"content": "资料不足，待补充。", "used_rows": [], "research_gaps": []},
                        "stub-model",
                    )
                # 锚到行首：JSON 示例里的 `[K1] 形式的引用标记` 不能被当成片段
                snippet = re.search(rf"(?m)^\[{keys[0]}\] (.+)$", user)
                text = (snippet.group(1) if snippet else "").strip()
                wants_gaps = "是否顺带产出 research_gaps：是" in user
                return (
                    {
                        "content": f"{text[:80]}（依据片段 [{keys[0]}]）",
                        "used_rows": [1],
                        "research_gaps": ["待补充"] if wants_gaps else [],
                    },
                    "stub-model",
                )
            keys = sorted(set(re.findall(r"\[(K\d+)\]", user)), key=lambda item: int(item[1:]))
            assert keys, "提示词中必须包含带编号的资料块"
            first = keys[0]
            second = keys[1] if len(keys) > 1 else keys[0]
            body = [
                {
                    "heading": "研究背景与问题",
                    "content": f"{_block_text(user, first)[:80]}（依据片段 [{first}]）",
                },
                {
                    "heading": "主要方法路线",
                    "content": f"{_block_text(user, second)[:80]}（依据片段 [{second}]）",
                },
            ][:sections]
            payload = {
                "sections": body,
                "comparison_table": {
                    "columns": ["维度", "研究A"],
                    "rows": [["扫描速度", f"提高则致密度下降 [{first}]"]],
                },
                "timeline": [{"year": 2024, "event": f"原位质量预测研究 [{second}]"}],
                "research_gaps": [f"{_block_text(user, first)[:40]}（待补充 [{first}]）"],
            }
            return payload, "stub-model"

        # **三个模块都要换**：抽表、分节撰写各自 import 了 chat_json，
        # 只换 review 那个等于让另外两步去打真模型（会被 not_configured 兜成
        # 「抽取表 unavailable」，测试照绿不误 —— 但断言的内容是假的）
        for module in ("review", "review_extract", "review_sections"):
            monkeypatch.setattr(f"app.services.{module}.chat_json", _stub)

    return _install


@pytest.fixture
def patch_session_local(monkeypatch, session_factory):
    """让后台任务使用测试库的会话工厂。见模块 docstring 最后一段。"""
    monkeypatch.setattr(job_runner, "SessionLocal", session_factory)
    return session_factory


def test_async_generate_returns_202_and_job(db, client, make_user, bearer, make_document, small_chunks, llm_stub, patch_session_local) -> None:
    """`?async=true` 立刻返回 202 + job_id，任务真的建成 queued/running。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    llm_stub()

    resp = client.post(
        f"{REVIEWS}?async=true",
        headers=bearer(user),
        json={"topic": "激光选区熔化致密度", "max_chunks": 6},
    )

    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["job_id"]
    assert body["kind"] == JobKind.review.value
    # 202 只是受理，不保证跑完
    assert body["status"] in {
        JobStatus.queued.value,
        JobStatus.running.value,
        JobStatus.succeeded.value,
    }


def test_async_job_becomes_succeeded_with_result_ref(db, client, make_user, bearer, make_document, small_chunks, llm_stub, patch_session_local) -> None:
    """轮询到终态：succeeded，result_ref 指向一条真实综述。

    TestClient 会把 BackgroundTasks 跑完才返回响应（Starlette 的行为），
    所以这里不必真等 —— 这也正好说明同步与异步共用同一段执行代码。
    """
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    llm_stub()

    created = client.post(
        f"{REVIEWS}?async=true",
        headers=bearer(user),
        json={"topic": "激光选区熔化致密度", "max_chunks": 6},
    )
    job_id = created.json()["job_id"]

    polled = client.get(f"{JOBS}/{job_id}", headers=bearer(user))
    assert polled.status_code == 200, polled.text
    job = polled.json()
    assert job["status"] == JobStatus.succeeded.value
    assert job["result_ref"]
    assert job["progress_current"] == job["progress_total"] > 0
    assert job["elapsed_seconds"] >= 0

    # result_ref 必须真的能打开
    detail = client.get(f"{REVIEWS}/{job['result_ref']}", headers=bearer(user))
    assert detail.status_code == 200
    assert detail.json()["status"] == "completed"


def test_async_generate_with_doc_ids_succeeds(
    db, client, make_user, bearer, make_document, small_chunks, llm_stub, patch_session_local
) -> None:
    """**传了 doc_ids 的综述也必须能跑完**（2026-12-13 修复的回归测试）。

    修之前：`POST /reviews` 只要 `doc_ids` 非空就 500，报
    `'str' object has no attribute 'hex'`。

    根因是类型在途中丢了：API 层把 `payload.doc_ids` 存进 job 时
    `[str(item) for item in ...]`（jobs.payload 是 JSON，只能存字符串），
    而 `_run_review` 直接把它交给服务层，服务层 `db.get(Document, str)` 时
    SQLAlchemy 的 UUID 处理器对 str 调 `.hex` → AttributeError。

    **为什么既有测试全绿却没发现**：本文件所有用例都只传 `topic`、不传 `doc_ids`；
    而 `test_review.py` 直接调服务层，传的是 UUID 对象。两条路都不经过
    「HTTP → job payload → 服务层」这条真实链路 —— 这正是项目历史上
    「做了但接不上」的同一类缺陷（后端能力真实、测试齐全、前端入口挂了）。
    """
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)
    llm_stub()

    resp = client.post(
        f"{REVIEWS}?async=true",
        headers=bearer(user),
        # 传的是 JSON 字符串 —— 与前端勾选文献后发出的请求一致
        json={"topic": "激光选区熔化致密度", "doc_ids": [str(document.id)], "max_chunks": 6},
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    polled = client.get(f"{JOBS}/{job_id}", headers=bearer(user))
    assert polled.status_code == 200, polled.text
    job = polled.json()
    assert job["status"] == JobStatus.succeeded.value, job.get("error")
    assert job["result_ref"]


def test_sync_generate_with_doc_ids_succeeds(
    db, client, make_user, bearer, make_document, small_chunks, llm_stub
) -> None:
    """同步模式同样要能带 doc_ids —— 两种模式共用 `_run_review`，别只修一条。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)
    llm_stub()

    resp = client.post(
        REVIEWS,
        headers=bearer(user),
        json={"topic": "激光选区熔化致密度", "doc_ids": [str(document.id)], "max_chunks": 6},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["id"]


def test_async_job_visible_across_requests(db, client, make_user, bearer, make_document, small_chunks, llm_stub, patch_session_local) -> None:
    """「关掉页面再回来」：任务状态存在服务端，不依赖前端内存。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    llm_stub()

    job_id = client.post(
        f"{REVIEWS}?async=true",
        headers=bearer(user),
        json={"topic": "激光选区熔化致密度", "max_chunks": 6},
    ).json()["job_id"]

    # 模拟重新打开页面：全新请求，只凭 job_id
    listing = client.get(f"{JOBS}?kind=review", headers=bearer(user)).json()
    assert any(item["id"] == job_id for item in listing["items"])


def test_async_without_model_marks_job_failed(db, client, make_user, bearer, make_document, patch_session_local) -> None:
    """未配置模型时：202 已返回，只能把失败记进 job（error_code 供前端分支）。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)

    job_id = client.post(
        f"{REVIEWS}?async=true", headers=bearer(user), json={"topic": "激光选区熔化致密度"}
    ).json()["job_id"]

    job = client.get(f"{JOBS}/{job_id}", headers=bearer(user)).json()
    assert job["status"] == JobStatus.failed.value
    assert job["error_code"] == "MODEL_NOT_CONFIGURED"
    assert "LLM_BASE_URL" in job["error"]


def test_sync_mode_still_returns_201_and_creates_job(db, client, make_user, bearer, make_document, small_chunks, llm_stub) -> None:
    """同步模式行为不变（201 + 详情），但**也**留下 job 记录。

    这条是防「两条链路一条腐坏」的守卫：同步与异步共用 `job_runner.run_job`，
    若哪天有人给同步路径另写一套，这条用例会立刻发现 job 没被建。
    """
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    llm_stub()

    resp = client.post(
        REVIEWS, headers=bearer(user), json={"topic": "激光选区熔化致密度", "max_chunks": 6}
    )
    assert resp.status_code == 201, resp.text
    review_id = resp.json()["id"]

    jobs = client.get(f"{JOBS}?kind=review", headers=bearer(user)).json()["items"]
    assert len(jobs) == 1
    assert jobs[0]["status"] == JobStatus.succeeded.value
    assert jobs[0]["result_ref"] == review_id


def test_cancel_queued_job_directly(db, client, make_user, bearer, patch_session_local) -> None:
    """queued 任务取消后立刻是 cancelled（不用等检查点）。"""
    user = make_user(email="member@imut.edu.cn")

    # 直接建 job 不走生成（避免 202 之后就被 TestClient 跑完了）
    from app.services import jobs as jobs_service

    job = jobs_service.enqueue(
        db, owner=user, kind=JobKind.review.value, title="待取消", commit=True
    )
    assert job.status == JobStatus.queued.value

    resp = client.post(f"{JOBS}/{job.id}/cancel", headers=bearer(user))
    assert resp.status_code == 200
    assert resp.json()["status"] == JobStatus.cancelled.value


def test_cancel_terminal_job_is_idempotent(db, client, make_user, bearer, make_document, small_chunks, llm_stub, patch_session_local) -> None:
    """已成功的任务再点取消：不报错、不改状态、不丢结果。

    幂等是必须的 —— 前端浮窗可能同时有「完成 toast」和「取消按钮」，
    用户点晚了不该看到 500。
    """
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    llm_stub()

    job_id = client.post(
        f"{REVIEWS}?async=true",
        headers=bearer(user),
        json={"topic": "激光选区熔化致密度", "max_chunks": 6},
    ).json()["job_id"]

    resp = client.post(f"{JOBS}/{job_id}/cancel", headers=bearer(user))
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == JobStatus.succeeded.value
    assert body["cancel_requested"] is False
    assert body["result_ref"]


def test_other_users_job_is_404(db, client, make_user, bearer, patch_session_local) -> None:
    """别人的 job 一律 404 —— 不让接口变成存在性探针。"""
    alice = make_user(email="alice@imut.edu.cn")
    bob = make_user(email="bob@imut.edu.cn")

    from app.services import jobs as jobs_service

    job = jobs_service.enqueue(
        db, owner=alice, kind=JobKind.review.value, title="alice 的", commit=True
    )

    assert client.get(f"{JOBS}/{job.id}", headers=bearer(alice)).status_code == 200
    assert client.get(f"{JOBS}/{job.id}", headers=bearer(bob)).status_code == 404
    assert client.post(f"{JOBS}/{job.id}/cancel", headers=bearer(bob)).status_code == 404


def test_cancel_mid_run_discards_partial_review(
    db, make_user, make_document, small_chunks, llm_stub, patch_session_local, monkeypatch
) -> None:
    """**取消不写半成品**：跑到生成阶段被取消，那条 status=generating 的综述必须被删掉。

    怎么造出这个窗口：让桩模型在**被调用时**把 job 置为 cancel_requested
    （等同「用户恰在大模型调用期间点了取消」）。大模型调用不可中断，
    取消只能在调用后的第一个检查点生效 —— 这正是真实时序。

    若不清理，用户取消后会在列表里看到一条永远「生成中」的空壳，
    既点不开也删不掉（他不知道要删）。
    """
    from app.services import jobs as jobs_service
    from app.schemas.review import GenerateReviewRequest  # noqa: F401  仅作类型提示

    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    llm_stub()

    job = jobs_service.enqueue(
        db,
        owner=user,
        kind=JobKind.review.value,
        title="会被取消的综述",
        payload={"topic": "激光选区熔化致密度", "max_chunks": 6},
        progress_total=5,
    )

    def _install_cancel_hook(_monkeypatch=monkeypatch):
        """在桩模型外面再包一层：调用即请求取消（使用同一个会话，能读到 job）。"""
        import app.services.review as review_module
        import app.services.review_sections as section_module

        original = review_module.chat_json
        original_section = section_module.chat_json
        # 抽表那一步会自己吞 LLMError；真正跑在「拿到 review 之后」的是分节撰写，
        # 取消窗口要在那一层造（只包 review 的话分节根本不会触发这个钩子）
        section_module_local = section_module

        def _wrapped(**kwargs):
            # 直接改 ORM 对象：同步执行，job 就在当前会话里
            job.cancel_requested = True
            db.commit()
            return original(**kwargs)

        def _wrapped_section(**kwargs):
            job.cancel_requested = True
            db.commit()
            return original_section(**kwargs)

        monkeypatch.setattr("app.services.review.chat_json", _wrapped)
        monkeypatch.setattr("app.services.review_sections.chat_json", _wrapped_section)

    _install_cancel_hook()
    job_runner.run_job(job.id, session=db)
    db.refresh(job)

    assert job.status == JobStatus.cancelled.value
    assert job.result_ref is None
    # 半成品必须被删掉
    assert db.query(Review).filter(Review.id == uuid.UUID(job.id.hex)).count() == 0
    assert db.query(Review).count() == 0


def test_reap_orphans_discards_partial_review(db, make_user, patch_session_local) -> None:
    """**扫尾必须清半成品**：进程崩溃时那条 status=generating 的综述不能留着。

    真实复现（2026-12-04）：强杀后端模拟崩溃，重启后 job 正确标成 failed，
    但 `reviews` 里留下一条 `generating` 的记录 —— 用户在列表里看到一条
    永远「生成中」、点不开也删不掉的东西。第一版 `reap_orphans` 只改 job
    状态，没清数据。

    这条用例锁住「job 标失败 + 半成品被删」两件事必须同时发生。
    """
    from app.models.review import Review, ReviewStatus
    from app.services import jobs as jobs_service

    user = make_user(email="member@imut.edu.cn")
    review = Review(
        title="崩溃前建的空壳",
        topic="激光选区熔化",
        status=ReviewStatus.generating.value,
        owner_id=user.id,
        doc_ids=[],
    )
    db.add(review)
    db.commit()
    db.refresh(review)

    job = jobs_service.enqueue(
        db,
        owner=user,
        kind=JobKind.review.value,
        title="会被崩溃中断",
        progress_total=5,
    )
    jobs_service.transition(db, job, JobStatus.running.value)
    job.result_ref = str(review.id)  # 模拟 on_created 已经记下了
    db.commit()

    # 先存下 id：`expire_all()` 之后 ORM 对象属性全部过期，再访问 `review.id`
    # 会触发重新加载，而那一行已被删 → ObjectDeletedError（第一版就栽在这）
    review_id = review.id
    job_id = job.id

    job_runner.reap_orphans()
    db.expire_all()

    reloaded = db.get(Job, job_id)
    assert reloaded is not None
    assert reloaded.status == JobStatus.failed.value
    assert reloaded.result_ref is None, "扫尾后不能再指向已被删的半成品"
    # 半成品必须没了
    assert db.get(Review, review_id) is None


def test_reap_orphans_marks_stale_jobs_failed(db, make_user, patch_session_local) -> None:
    """服务重启扫尾：running / queued 都标 failed，前端不会永远转圈。"""
    from app.services import jobs as jobs_service

    user = make_user(email="member@imut.edu.cn")
    running = jobs_service.enqueue(db, owner=user, kind=JobKind.review.value, title="跑一半")
    jobs_service.transition(db, running, JobStatus.running.value)
    queued = jobs_service.enqueue(db, owner=user, kind=JobKind.idea.value, title="还没跑")
    done = jobs_service.enqueue(db, owner=user, kind=JobKind.brief.value, title="已完成")
    jobs_service.transition(db, done, JobStatus.running.value)
    jobs_service.transition(db, done, JobStatus.succeeded.value, result_ref="r-9")

    handled = job_runner.reap_orphans()
    assert handled == 2

    db.expire_all()
    for job_id, expected in [
        (running.id, JobStatus.failed.value),
        (queued.id, JobStatus.failed.value),
        (done.id, JobStatus.succeeded.value),  # 终态不动
    ]:
        job = db.get(Job, job_id)
        assert job is not None
        assert job.status == expected
    assert db.get(Job, running.id).error_code == "SERVICE_RESTARTED"
    assert db.get(Job, done.id).result_ref == "r-9"


def test_lifespan_reaps_stale_jobs_on_startup(db, make_user, session_factory, monkeypatch) -> None:
    """**启动时确实会扫尾** —— 守的是 lifespan 那一步，不是 `reap_orphans` 函数。

    为什么单独一条：上面两条用例是**直接调函数**，绕过了 lifespan。
    「应用启动的那一刻会去调它」这件事，2026-12-09 之前一次都没被验证过 ——

    `client` fixture 的 `with TestClient(app)` 会触发 lifespan，而 lifespan 里的
    `reap_orphans()` 用的是 `job_runner.SessionLocal`（应用自己的会话工厂，
    绑在 `:memory:` 上但从未建表），于是必然 `no such table: jobs`。
    异常被 `except Exception: logger.exception(...)` 吞掉，测试照样全绿。
    症状只有一个：每跑一条用例，日志里多一条 ERROR。

    现在 conftest 的 `client` 已经 patch 了 `SessionLocal`，这条用例再补上
    「把 running 任务留在库里 → 新起一次 app → 它变成 failed」的完整链路。
    """
    from fastapi.testclient import TestClient

    from app.db.session import get_db
    from app.main import create_app
    from app.services import jobs as jobs_service

    user = make_user(email="restart@imut.edu.cn")
    job = jobs_service.enqueue(
        db, owner=user, kind=JobKind.review.value, title="重启前还在跑"
    )
    jobs_service.transition(db, job, JobStatus.running.value)
    job_id = job.id

    # 模拟「进程重启」：新建 app 并进入 TestClient，让 lifespan 真跑一遍。
    # 这里必须自己 patch 一次，因为本用例不走 `client` fixture
    # （那个 fixture 一进就把 lifespan 跑完了，没法在它之前埋数据）。
    monkeypatch.setattr(job_runner, "SessionLocal", session_factory)
    app = create_app()

    def _override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app):
        pass  # 只要进一次上下文，lifespan 就完整跑完（含扫尾）

    db.expire_all()
    reloaded = db.get(Job, job_id)
    assert reloaded is not None
    assert reloaded.status == JobStatus.failed.value, "启动扫尾没生效"
    assert reloaded.error_code == "SERVICE_RESTARTED"
    assert reloaded.finished_at is not None
