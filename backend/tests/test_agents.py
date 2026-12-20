"""多智能体协作（Sprint 10）用例。

覆盖点：
- 目录/路由预览/执行/历史/统计五个接口的契约与权限边界；
- 主控路由：未配置大模型时回退规则路由并**如实标注**；
- 链式协作：多 Agent 顺序执行且前序结果进入上下文；
- 失败不隐藏：参数缺失 → run 落 failed、steps 记录到具体步骤与原因，且不产出编造结果；
- 管理员专属 Agent 对普通成员既不被路由也不可执行。
"""

from __future__ import annotations

from app.models.user import UserRole


# ---------------- 目录与路由 ----------------


def test_catalog_lists_all_agents(client, make_user, bearer):
    user = make_user()
    response = client.get("/api/v1/agents/catalog", headers=bearer(user))
    assert response.status_code == 200
    catalog = response.json()
    keys = {item["key"] for item in catalog}
    assert {
        "search",
        "parse",
        "library",
        "review",
        "idea",
        "domain",
        "brief",
        "feedback",
        "progress",
        "compliance",
    } <= keys
    for item in catalog:
        assert item["name"] and item["description"]


def test_route_preview_uses_rule_fallback_when_model_missing(client, make_user, bearer):
    """未配置大模型时必须如实说明用了规则路由，而不是伪装成模型决策。"""
    user = make_user()
    response = client.post(
        "/api/v1/agents/route",
        headers=bearer(user),
        json={"task": "帮我统计一下文献库有多少篇论文"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["agent"] == "library"
    assert "规则路由" in payload["reason"]
    assert "大模型路由不可用" in payload["reason"]
    assert payload["model"] is None


def test_route_preview_never_routes_member_to_admin_only_agent(client, make_user, bearer):
    """普通成员不会拿到管理员专属 Agent（避免必然失败的路由）。"""
    user = make_user()
    response = client.post(
        "/api/v1/agents/route",
        headers=bearer(user),
        json={"task": "看一下系统审计日志和合规模块的情况"},
    )
    assert response.status_code == 200
    assert response.json()["agent"] != "compliance"


# ---------------- 执行 ----------------


def test_run_explicit_agent_succeeds_and_persists(client, db, make_user, bearer, make_document):
    owner = make_user()
    make_document(owner=owner)

    response = client.post(
        "/api/v1/agents/run",
        headers=bearer(owner),
        json={"task": "看看文献库现状", "agent": "library"},
    )
    assert response.status_code == 201
    run = response.json()

    assert run["status"] == "succeeded"
    assert run["agent"] == "library"
    assert run["route_reason"] == "用户显式指定 Agent"
    assert len(run["steps"]) == 1
    assert run["steps"][0]["agent"] == "library"
    assert run["steps"][0]["status"] == "succeeded"
    assert run["result"]["library"]["document_total"] == 1
    assert run["duration_ms"] >= 0
    # 未配置大模型时汇总答复必须标注来源
    assert "未配置大模型" in (run["answer"] or "")

    # 落库可查（历史与详情）
    history = client.get("/api/v1/agents/runs", headers=bearer(owner)).json()
    assert [item["id"] for item in history] == [run["id"]]
    detail = client.get(f"/api/v1/agents/runs/{run['id']}", headers=bearer(owner))
    assert detail.status_code == 200
    assert detail.json()["task"] == "看看文献库现状"


def test_run_auto_routes_by_rule_and_executes(client, make_user, bearer):
    user = make_user()
    response = client.post(
        "/api/v1/agents/run",
        headers=bearer(user),
        json={"task": "盘点一下当前待办和积压的任务"},
    )
    assert response.status_code == 201
    run = response.json()
    assert run["agent"] == "progress"
    assert "规则路由" in run["route_reason"]
    assert run["status"] == "succeeded"
    assert "pending_brief_reviews" in run["result"]["progress"]


def test_run_unknown_agent_is_rejected(client, make_user, bearer):
    user = make_user()
    response = client.post(
        "/api/v1/agents/run",
        headers=bearer(user),
        json={"task": "随便做点什么", "agent": "not-exist"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "UNKNOWN_AGENT"


def test_run_chain_executes_agents_in_order(client, make_user, bearer, make_document):
    """链式协作：两个 Agent 顺序执行，且都拿到前序上下文。"""
    owner = make_user()
    make_document(owner=owner)

    response = client.post(
        "/api/v1/agents/run",
        headers=bearer(owner),
        json={"task": "先看文献库再看进度", "chain": ["library", "progress"]},
    )
    assert response.status_code == 201
    run = response.json()
    assert run["status"] == "succeeded"
    assert [step["agent"] for step in run["steps"]] == ["library", "progress"]
    assert all(step["status"] == "succeeded" for step in run["steps"])
    assert set(run["result"]) == {"library", "progress"}
    assert "显式链式协作" in run["route_reason"]


def test_failure_is_recorded_without_fabricating_result(client, make_user, bearer):
    """解析 Agent 缺少 doi/url/bibtex 时必须明确失败，不得返回编造元数据。"""
    user = make_user()
    response = client.post(
        "/api/v1/agents/run",
        headers=bearer(user),
        json={"task": "解析这篇文献", "agent": "parse"},
    )
    assert response.status_code == 201
    run = response.json()

    assert run["status"] == "failed"
    assert run["result"] is None
    assert "第 1 步" in run["error"]
    assert "解析 Agent" in run["error"]
    assert run["steps"][0]["status"] == "failed"
    assert "doi" in run["steps"][0]["error"]


def test_chain_stops_at_first_failure_and_keeps_completed_steps(client, make_user, bearer):
    """链中某步失败即中断，已完成步骤的结果保留，后续步骤不执行（不装成功）。"""
    user = make_user()
    response = client.post(
        "/api/v1/agents/run",
        headers=bearer(user),
        json={"task": "先统计再解析", "chain": ["library", "parse", "progress"]},
    )
    assert response.status_code == 201
    run = response.json()

    assert run["status"] == "failed"
    assert [step["agent"] for step in run["steps"]] == ["library", "parse"]
    assert run["steps"][0]["status"] == "succeeded"
    assert run["steps"][1]["status"] == "failed"
    assert "progress" not in run["result"]


def test_admin_only_agent_denied_for_member_but_allowed_for_admin(
    client, make_user, bearer
):
    member = make_user(email="member2@imut.edu.cn")
    admin = make_user(
        email="admin2@imut.edu.cn", role=UserRole.admin, full_name="管理员"
    )

    denied = client.post(
        "/api/v1/agents/run",
        headers=bearer(member),
        json={"task": "查一下审计与合规", "agent": "compliance"},
    )
    assert denied.status_code == 201
    denied_run = denied.json()
    assert denied_run["status"] == "failed"
    assert denied_run["steps"][0]["status"] == "denied"
    assert "仅管理员" in denied_run["steps"][0]["error"]

    allowed = client.post(
        "/api/v1/agents/run",
        headers=bearer(admin),
        json={"task": "查一下审计与合规", "agent": "compliance"},
    )
    assert allowed.status_code == 201
    allowed_run = allowed.json()
    assert allowed_run["status"] == "succeeded"
    assert allowed_run["result"]["compliance"]["audit_total"] >= 1
    assert allowed_run["result"]["compliance"]["checks"]


# ---------------- 越权与统计 ----------------


def test_run_detail_is_scoped_to_owner(client, make_user, bearer):
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn")

    created = client.post(
        "/api/v1/agents/run",
        headers=bearer(owner),
        json={"task": "看文献库", "agent": "library"},
    ).json()

    forbidden = client.get(f"/api/v1/agents/runs/{created['id']}", headers=bearer(other))
    assert forbidden.status_code == 404
    assert forbidden.json()["code"] == "RUN_NOT_FOUND"

    admin = make_user(email="admin3@imut.edu.cn", role=UserRole.admin)
    assert (
        client.get(f"/api/v1/agents/runs/{created['id']}", headers=bearer(admin)).status_code
        == 200
    )


def test_history_only_lists_own_runs_for_member(client, make_user, bearer):
    first = make_user(email="first@imut.edu.cn")
    second = make_user(email="second@imut.edu.cn")

    client.post(
        "/api/v1/agents/run", headers=bearer(first), json={"task": "看文献库", "agent": "library"}
    )
    client.post(
        "/api/v1/agents/run", headers=bearer(second), json={"task": "看进度", "agent": "progress"}
    )

    mine = client.get("/api/v1/agents/runs", headers=bearer(first)).json()
    assert len(mine) == 1
    assert mine[0]["task"] == "看文献库"


def test_history_brief_carries_steps_count(client, make_user, bearer, monkeypatch):
    """历史列表带 steps_count（I3-3）：单 Agent=1、两步链=2。

    列表里的 `agent` 存的是第一步的 key（链式协作也一样），没有这个数，
    前端历史列表分不清「单 Agent」和「协作链」。steps 本身太大不能带出来。
    """
    from app.services.agents import orchestrator

    def _fake_execute(spec, db, *, actor, task, params, context):
        if spec.key == "search":
            return {"mode": "library", "query": "激光", "hit_count": 0, "hits": []}
        return {"ok": True}

    monkeypatch.setattr(orchestrator.registry, "execute", _fake_execute)
    monkeypatch.setattr(orchestrator, "_summarize", lambda *a, **kw: ("摘要", None))

    user = make_user()
    client.post(
        "/api/v1/agents/run", headers=bearer(user), json={"task": "看文献库", "agent": "library"}
    )
    client.post(
        "/api/v1/agents/run",
        headers=bearer(user),
        json={"task": "激光", "chain": ["search", "qa"]},
    )

    history = client.get("/api/v1/agents/runs", headers=bearer(user)).json()
    by_task = {item["task"]: item for item in history}
    assert by_task["看文献库"]["steps_count"] == 1
    assert by_task["激光"]["steps_count"] == 2
    # 链式运行的 agent 是第一步，所以只凭它分不清单 Agent 与链 —— 正是要 steps_count 的原因
    assert by_task["激光"]["agent"] == "search"


def test_stats_reports_success_and_failure(client, make_user, bearer):
    user = make_user()
    client.post(
        "/api/v1/agents/run", headers=bearer(user), json={"task": "看文献库", "agent": "library"}
    )
    client.post(
        "/api/v1/agents/run", headers=bearer(user), json={"task": "解析", "agent": "parse"}
    )

    stats = client.get("/api/v1/agents/stats", headers=bearer(user)).json()
    assert stats["total"] == 2
    assert stats["succeeded"] == 1
    assert stats["failed"] == 1
    assert stats["success_rate"] == 0.5
    assert stats["by_agent"] == {"library": 1, "parse": 1}
    assert stats["llm_configured"] is False


def test_agents_require_authentication(client):
    assert client.get("/api/v1/agents/catalog").status_code == 401
    assert client.post("/api/v1/agents/run", json={"task": "x"}).status_code == 401
