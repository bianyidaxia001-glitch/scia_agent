"""生产环境不暴露交互式文档（2026-12-10 复验补）。

## 为什么这条要单独测

`/docs` 与 `/api/v1/openapi.json` 把 **248 个路径、305 个操作、全部请求/响应 schema
和错误码**摊开给任何能访问到的人。对开发是便利，对生产是「侦察成本几乎为零」。

原先 `docs_url="/docs"` 是**写死的**，`ENV=prod` 也照开。修法是在 `create_app()`
里按 `settings.ENV` 判断 —— 而 ENV 在 `validate_runtime()` 里已被校验过
（prod 必须给 ≥32 字节的真 SECRET_KEY），所以这个判据是可信的。

## 为什么不用 `monkeypatch.setenv` 改 ENV 再 `create_app()`

`get_settings()` 带 `lru_cache`，改环境变量不会重新读取。这里直接
`monkeypatch.setattr(settings, "ENV", "prod")` 改**已加载的实例**，
测的是 `create_app()` 里那个分支，不是配置加载链路（那条另有测试守）。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app


@pytest.fixture
def prod_client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """ENV=prod 的应用实例。

    不能直接用 `client` 夹具：它是模块级 `create_app()` 的产物（ENV=dev）。
    """
    settings = get_settings()
    monkeypatch.setattr(settings, "ENV", "prod", raising=False)
    # 关掉 lifespan 里的定时器/任务扫尾：这里只测路由，不需要副作用
    monkeypatch.setattr(settings, "SCHEDULER_ENABLED", False, raising=False)
    return TestClient(create_app())


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/api/v1/openapi.json"])
def test_docs_are_closed_in_prod(prod_client: TestClient, path: str) -> None:
    """生产环境这三个都必须是 404。"""
    r = prod_client.get(path)
    assert r.status_code == 404, f"ENV=prod 时 {path} 仍然可达（{r.status_code}）"


@pytest.mark.parametrize("path", ["/docs", "/api/v1/openapi.json"])
def test_docs_are_open_in_dev(client: TestClient, path: str) -> None:
    """对照组：开发环境必须还能开 —— 否则「关掉了」可能只是「全关掉了」。

    没有这一条，上面的修复可以靠「无条件关掉 docs」通过，
    而那会把日常开发体验一起废掉。
    """
    assert client.get(path).status_code == 200
