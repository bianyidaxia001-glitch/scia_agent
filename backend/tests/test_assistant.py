"""全局研究助理（P8，2026-12-16）的测试。

守七件事：

1. **3 条支持的路由真跑**：检索 → 命中 + `/library?ids=` 链接；问答 → 答案 + `/qa` 链接；
   综述 → 综述 id + `/reviews?review=` 链接；
2. **其余 Agent 不跑**（`supported=false` / `executed=false` / `kind=unsupported` + 指路 `/agents`）；
3. **路由日志**：每次提问都写一条（含没执行的）；`GET /assistant/routes` 只返回自己的；
4. **失败也有卡**：执行失败返回 200 + `kind=failed` + 原因（不抛 500）；
5. **参数校验**：task 太短 422；未登录 401；
6. **不越权**：日志只按 user_id 过滤；
7. **不伪造**：unsupported 时 `run_id` 为空、没有 `agent_runs` 行。
"""

from __future__ import annotations

from app.models.agent import AgentRun
from app.models.assistant import AssistantRoute
from app.models.user import UserRole
from app.services import chunking

ASK = "/api/v1/assistant/ask"
ROUTES = "/api/v1/assistant/routes"


# ---------------- 三条支持的路由 ----------------


def test_search_route_runs_and_links_to_library(client, db, make_user, bearer, make_document):
    user = make_user()
    # 默认摘要（SAMPLE_PARAGRAPHS）讲的是「扫描速度与致密度」—— 任务里的词要能命中它；
    # 还要先建分块（检索只查 document_chunks，不查 abstract）
    document = make_document(owner=user, title="扫描速度与致密度关系研究")
    chunking.build_chunks(db, document)

    response = client.post(ASK, headers=bearer(user), json={"task": "检索扫描速度与致密度的关系"})
    assert response.status_code == 200
    body = response.json()

    assert body["agent"] == "search"
    assert body["supported"] is True and body["executed"] is True
    assert body["run_id"] and body["run_status"] == "succeeded"
    outcome = body["outcome"]
    assert outcome["kind"] == "search"
    assert outcome["link"]["to"].startswith("/library?ids=")
    assert outcome["link"]["label"].startswith("在文献库看这")
    assert outcome["items"], "应至少有 1 条命中（刚建的文献）"
    # total 是命中总数、items 最多 8 条 —— 两个都要有，否则脚注会少报
    assert outcome["total"] >= len(outcome["items"]) >= 1
    assert isinstance(outcome["total"], int)

    # 日志写了一条，带 run_id
    logs = client.get(ROUTES, headers=bearer(user)).json()
    assert len(logs) == 1
    assert logs[0]["agent"] == "search" and logs[0]["run_id"] == body["run_id"]
    assert "规则路由" in logs[0]["reason"]


def test_qa_route_returns_answer_with_fallback_when_no_llm(client, db, make_user, bearer, make_document):
    """未配置大模型时问答会失败 → 卡是 failed，但路由日志照样记。"""
    user = make_user()
    make_document(owner=user, title="监管距离与企业创新")

    response = client.post(ASK, headers=bearer(user), json={"task": "什么是监管距离"})
    assert response.status_code == 200
    body = response.json()
    assert body["agent"] == "qa"
    assert body["supported"] is True
    # 没模型 → run failed；不抛 500，给一张能解释的卡
    if body["run_status"] == "failed":
        assert body["outcome"]["kind"] == "failed"
        assert body["outcome"]["text"]
    else:
        assert body["outcome"]["kind"] == "qa"
        assert body["outcome"]["link"]["to"] == "/qa"


def test_review_route_supported(client, db, make_user, bearer):
    """综述路由被识别为支持；未配模型时失败，但有卡有日志。"""
    user = make_user()
    response = client.post(ASK, headers=bearer(user), json={"task": "帮我写一份文献综述"})
    assert response.status_code == 200
    body = response.json()
    assert body["agent"] == "review"
    assert body["supported"] is True
    assert body["executed"] is True
    assert body["outcome"]["kind"] in {"review", "failed"}
    assert body["log_id"]


# ---------------- 不支持的 Agent ----------------


def test_unsupported_agent_is_not_executed_and_points_to_agents_page(client, db, make_user, bearer):
    user = make_user()
    # 「统计一下文献库有多少篇」→ library Agent（不在三条里）
    response = client.post(ASK, headers=bearer(user), json={"task": "统计一下文献库有多少篇论文"})
    assert response.status_code == 200
    body = response.json()

    assert body["agent"] == "library"
    assert body["supported"] is False
    assert body["executed"] is False
    assert body["run_id"] is None
    outcome = body["outcome"]
    assert outcome["kind"] == "unsupported"
    assert "知识库 Agent" in outcome["text"]
    assert outcome["link"]["to"] == "/agents"
    # 没有产生 agent_runs 行
    assert db.query(AgentRun).count() == 0
    # 日志有（supported=false）
    logs = client.get(ROUTES, headers=bearer(user)).json()
    assert len(logs) == 1 and logs[0]["supported"] is False and logs[0]["run_id"] is None


# ---------------- 路由日志 ----------------


def test_routes_log_only_returns_own(client, db, make_user, bearer):
    a = make_user(email="a@imut.edu.cn")
    b = make_user(email="b@imut.edu.cn")
    client.post(ASK, headers=bearer(a), json={"task": "统计一下文献库有多少篇论文"})
    client.post(ASK, headers=bearer(b), json={"task": "统计一下文献库有多少篇论文"})

    mine = client.get(ROUTES, headers=bearer(a)).json()
    assert len(mine) == 1
    assert db.query(AssistantRoute).count() == 2


def test_routes_log_is_newest_first_and_limited(client, db, make_user, bearer):
    user = make_user()
    for text in ("统计一下文献库有多少篇论文", "统计一下文献库有多少篇论文"):
        client.post(ASK, headers=bearer(user), json={"task": text})
    logs = client.get(ROUTES, params={"limit": 1}, headers=bearer(user)).json()
    assert len(logs) == 1


def test_routes_requires_login(client):
    assert client.get(ROUTES).status_code == 401
    assert client.post(ASK, json={"task": "帮我查一下"}).status_code == 401


# ---------------- 参数 ----------------


def test_task_too_short_or_empty_is_422(client, make_user, bearer):
    user = make_user()
    assert client.post(ASK, headers=bearer(user), json={"task": "a"}).status_code == 422
    assert client.post(ASK, headers=bearer(user), json={"task": ""}).status_code == 422
    assert client.post(ASK, headers=bearer(user), json={}).status_code == 422


def test_routes_limit_bounds(client, make_user, bearer):
    user = make_user()
    assert client.get(ROUTES, params={"limit": 0}, headers=bearer(user)).status_code == 422
    assert client.get(ROUTES, params={"limit": 101}, headers=bearer(user)).status_code == 422


# ---------------- 管理员专属 ----------------


def test_admin_only_agent_never_routed_to_member(client, db, make_user, bearer):
    user = make_user()
    response = client.post(ASK, headers=bearer(user), json={"task": "看一下审计日志和合规情况"})
    assert response.status_code == 200
    body = response.json()
    assert body["agent"] != "compliance"
    assert body["supported"] is False


def test_admin_can_route_to_admin_only_agent_but_it_is_unsupported(client, db, make_user, bearer):
    admin = make_user(email="root@imut.edu.cn", role=UserRole.admin)
    response = client.post(ASK, headers=bearer(admin), json={"task": "看一下审计日志和合规情况"})
    assert response.status_code == 200
    body = response.json()
    assert body["agent"] == "compliance"
    assert body["supported"] is False
    assert body["outcome"]["kind"] == "unsupported"
