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
    """就绪探针：必须逐项上报 database / redis 检查结果，状态与结果自洽。"""
    resp = client.get("/readyz")
    assert resp.status_code in {200, 503}
    body = resp.json()
    assert set(body["checks"]) == {"database", "redis"}
    expected = "ok" if all(body["checks"].values()) else "degraded"
    assert body["status"] == expected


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
