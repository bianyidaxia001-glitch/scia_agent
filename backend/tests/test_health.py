"""健康探针与路由装配的验收用例（对应验收矩阵 A1 / A4）。"""

from fastapi.testclient import TestClient

from app import __version__


def test_healthz_returns_ok(client: TestClient) -> None:
    """存活探针：进程存活即返回 200 + status=ok。"""
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert body["env"] in {"dev", "test", "prod"}


def test_readyz_reports_each_dependency(client: TestClient) -> None:
    """就绪探针：匿名请求逐项上报四个硬依赖检查，状态只由前三项（硬依赖）决定。

    2026-11-22 加了 storage 与 llm_key：
    - storage 是硬依赖（不可写时上传必然失败，容器该判未就绪）
    - llm_key 是软依赖（没配 Key 时浏览数据正常，只是生成类功能报错，不该让容器重启）

    2026-12-21（全面检查 P3-6）：`llm_key` 只对携带有效登录令牌的请求返回，
    匿名探针的 checks 里没有它 —— 见下一条用例。
    """
    resp = client.get("/readyz")
    assert resp.status_code in {200, 503}
    body = resp.json()
    assert set(body["checks"]) == {
        "database",
        "redis",
        "redis_enabled",
        "storage",
    }

    hard = ("database", "redis", "storage")
    expected = "ok" if all(body["checks"][k] for k in hard) else "degraded"
    assert body["status"] == expected


def test_readyz_llm_key_only_for_logged_in_callers(
    client: TestClient, make_user, bearer
) -> None:
    """`llm_key` 只给登录用户看（2026-12-21，P3-6）。

    匿名请求不该知道「这台机器有没有配模型」；带了有效令牌（前端登录后的首页）
    才返回这一项。探针的健康判定不受影响（hard_ready 本来就不看 llm_key）。
    """
    anon = client.get("/readyz")
    assert "llm_key" not in anon.json()["checks"], "匿名探针不该带 llm_key"

    user = make_user()
    authed = client.get("/readyz", headers=bearer(user))
    assert "llm_key" in authed.json()["checks"]

    # 坏令牌 / 过期令牌的握手失败等同匿名：不返回 llm_key，也不该 401/500（探针永远可答）
    bad = client.get("/readyz", headers={"Authorization": "Bearer not-a-jwt"})
    assert bad.status_code in {200, 503}
    assert "llm_key" not in bad.json()["checks"]


def test_readyz_treats_disabled_redis_as_not_applicable(
    client: TestClient, monkeypatch
) -> None:
    """Redis 未启用时按「不适用」处理（redis=True + redis_enabled=False）。

    演示环境是 SQLite 单机，不装 Redis；若把未启用判成不健康，健康检查就永远
    degraded，「看到 200 就正常」这个最基本的运维判据会失效。
    """
    monkeypatch.setattr("app.api.health.check_database", lambda: True)
    monkeypatch.setattr("app.api.health.check_storage", lambda: True)
    monkeypatch.setattr("app.api.health.check_llm_configured", lambda: True)
    monkeypatch.setattr("app.api.health.redis_enabled", lambda: False)
    monkeypatch.setattr("app.api.health.check_redis", lambda: True)

    resp = client.get("/readyz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["checks"]["redis"] is True
    assert body["checks"]["redis_enabled"] is False
    assert body["status"] == "ok"


def test_readyz_reports_redis_down_when_enabled(
    client: TestClient, monkeypatch
) -> None:
    """启用 Redis 但连不上 → 仍然 503（生产语义不变）。"""
    monkeypatch.setattr("app.api.health.check_database", lambda: True)
    monkeypatch.setattr("app.api.health.check_storage", lambda: True)
    monkeypatch.setattr("app.api.health.redis_enabled", lambda: True)
    monkeypatch.setattr("app.api.health.check_redis", lambda: False)

    resp = client.get("/readyz")
    assert resp.status_code == 503
    body = resp.json()
    assert body["checks"]["redis"] is False
    assert body["checks"]["redis_enabled"] is True
    assert body["status"] == "degraded"


def test_readyz_ignores_llm_key_for_hard_readiness(
    client: TestClient, make_user, bearer, monkeypatch
) -> None:
    """模型 Key 未配置只降级不返 503：否则演示环境会因为没填 Key 被判未就绪。

    带登录令牌调（2026-12-21 起 llm_key 只对登录用户返回）。
    """
    monkeypatch.setattr("app.api.health.check_database", lambda: True)
    monkeypatch.setattr("app.api.health.check_redis", lambda: True)
    monkeypatch.setattr("app.api.health.check_storage", lambda: True)
    monkeypatch.setattr("app.api.health.check_llm_configured", lambda: False)

    user = make_user()
    resp = client.get("/readyz", headers=bearer(user))
    assert resp.status_code == 200, "Key 没配不该让整体判未就绪"
    body = resp.json()
    assert body["checks"]["llm_key"] is False
    assert body["status"] == "ok"


def test_readyz_returns_503_when_storage_not_writable(
    client: TestClient, monkeypatch
) -> None:
    """存储不可写属于硬失败：数据库正常但上传会失败，这种「一半能用」必须报 503。"""
    monkeypatch.setattr("app.api.health.check_storage", lambda: False)
    resp = client.get("/readyz")
    assert resp.status_code == 503
    assert resp.json()["checks"]["storage"] is False


def test_readyz_returns_503_when_dependency_down(
    client: TestClient, monkeypatch
) -> None:
    """依赖不可用时，就绪探针必须返回 503，避免流量被打到未就绪实例。"""
    monkeypatch.setattr("app.api.health.check_database", lambda: False)
    resp = client.get("/readyz")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database"] is False


def test_readyz_never_returns_500_even_if_a_probe_raises(
    client: TestClient, monkeypatch
) -> None:
    """任何一项检查抛异常，都必须变成 `false` + 503，而不是 500。

    ## 为什么这条必须存在（2026-11-27 交付前实测）

    一个跑了 40 分钟的实例 `/readyz` 稳定 500，而新起的实例 200、业务接口全部正常，
    根因未能定位（stderr 随进程销毁）。但这次事故暴露了真问题：

    **500 与 503 的语义在运维上是两回事** —— 500 是「代码坏了，要人来看」，
    503 是「依赖没就绪，等一会儿」。探针报错必须落在后者。

    各 `check_*` 内部已经吞异常，所以这条测试针对的是「函数本身出问题」
    （签名改变、返回了非 bool、内部有未覆盖分支）这一类，是双保险。

    断言三件事：不 500 / 该项为 false / 整体 degraded。
    """
    def boom() -> bool:
        raise RuntimeError("探针内部炸了")

    monkeypatch.setattr("app.api.health.check_storage", boom)
    resp = client.get("/readyz")

    assert resp.status_code == 503, f"异常必须降级为 503，实际 {resp.status_code}"
    body = resp.json()
    assert body["checks"]["storage"] is False
    assert body["status"] == "degraded"


def test_readyz_coerces_non_bool_probe_results(
    client: TestClient, monkeypatch
) -> None:
    """检查函数返回非 bool 时按真值处理，不让响应模型校验炸成 500。

    `checks` 的声明类型是 `dict[str, bool]`。若某个 check 返回了字符串或 None，
    pydantic 可能在校验阶段抛错 —— 那又是一条「探针把自己搞成 500」的路径。
    """
    monkeypatch.setattr("app.api.health.check_storage", lambda: "yes")
    resp = client.get("/readyz")
    assert resp.status_code == 200
    assert resp.json()["checks"]["storage"] is True


def test_api_v1_prefix_works(client: TestClient) -> None:
    """版本化路由前缀装配正确。"""
    resp = client.get("/api/v1/ping")
    assert resp.status_code == 200
    assert resp.json() == {"pong": True}


def test_responses_declare_utf8_charset(client: TestClient) -> None:
    """所有 JSON 响应必须声明 UTF-8，避免中文被客户端按 Latin-1 解码成乱码。"""
    ok = client.get("/api/v1/auth/me")
    assert ok.headers["content-type"] == "application/json; charset=utf-8"

    created = client.get("/api/v1/ping")
    assert created.headers["content-type"] == "application/json; charset=utf-8"


def test_openapi_schema_covers_auth_and_admin(client: TestClient) -> None:
    """OpenAPI 文档可正常生成，且包含认证与管理员接口（防止响应模型定义错误）。"""
    resp = client.get("/api/v1/openapi.json")
    assert resp.status_code == 200
    paths = resp.json()["paths"]
    for path in (
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/me",
        "/api/v1/admin/users",
        "/api/v1/admin/users/{user_id}/approve",
        "/api/v1/admin/users/{user_id}/reject",
        "/api/v1/admin/audit-logs",
        "/api/v1/library/documents",
        "/api/v1/library/documents/import",
        "/api/v1/library/documents/upload",
        "/api/v1/library/documents/{document_id}/merge",
    ):
        assert path in paths, path
