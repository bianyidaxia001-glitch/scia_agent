"""错误码的两族约定（B4）。

## 为什么这值得一组用例

`code` 不是给人看的装饰。巡检脚本（`_工作区/_smoke_param_get.py`）靠它区分：

- `HTTP_404` → **路由没挂**（旧进程 / prefix 加两次）→ 真缺陷
- `REVIEW_NOT_FOUND` → 业务拒绝（无权/不存在）→ 正常

所以"前缀即族别"这条约定一旦被破坏，后果不是报错，而是**谎报**：
有人在接口里写 `raise ApiError(404, "HTTP_404", ...)`，巡检会把一次正常的
权限拒绝判成 P0 级部署事故，而排查方向会整个错（去查部署、去重启进程）。

2026-12-09 扫过全仓 **321 个 `ApiError` 调用点 / 172 个不同业务码**：
全部合规，0 个以 `HTTP_` 开头。这组用例的作用是**把这个状态锁住**，
而不是修一个已知的错。

## 三层判据

1. **静态**：所有 `ApiError(...)` 的字面量码必须 `^[A-Z][A-Z0-9_]*$` 且不以 `HTTP_` 开头；
2. **运行时**：框架级错误由统一处理器包成 `HTTP_<status>`；
3. **产物**：任何错误响应都必须带非空 `code`（前端 `ApiRequestError` 依赖它）。
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.errors import (
    ROUTE_MISSING_PREFIX,
    VALIDATION_ERROR_CODE,
    is_route_missing_code,
    route_missing_code,
)

APP_DIR = Path(__file__).resolve().parent.parent / "app"

#: 业务码格式：大写下划线，首字符是字母。`^[A-Z][A-Z0-9_]*$`
CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")

#: 抓 `ApiError(<status>, "<code>"` —— 只认字面量，变量拼接的码由运行时断言兜。
API_ERROR_LITERAL = re.compile(r"ApiError\(\s*\d+\s*,\s*[\"']([A-Za-z0-9_]*)[\"']")


def _all_python_files() -> list[Path]:
    return sorted(p for p in APP_DIR.rglob("*.py") if "__pycache__" not in p.parts)


def test_route_missing_prefix_helpers() -> None:
    """前缀判据本身要可靠 —— 巡检的判定全靠它。"""
    assert ROUTE_MISSING_PREFIX == "HTTP_"
    assert route_missing_code(404) == "HTTP_404"
    assert route_missing_code(503) == "HTTP_503"
    assert is_route_missing_code("HTTP_404") is True
    assert is_route_missing_code("HTTP_405") is True
    # 业务码**不能**被判成路由级，否则巡检会把正常拒绝报成缺陷
    assert is_route_missing_code("REVIEW_NOT_FOUND") is False
    assert is_route_missing_code("TOKEN_INVALID") is False
    # 前缀判据是"从头匹配"，中间出现 HTTP 不算
    assert is_route_missing_code("MY_HTTP_404") is False


def test_every_business_code_is_well_formed() -> None:
    """静态扫描：全仓 `ApiError(...)` 的码必须合法，且不许占用路由级前缀。"""
    offenders: list[str] = []
    seen: set[str] = set()
    total = 0
    for path in _all_python_files():
        text = path.read_text(encoding="utf-8")
        for match in API_ERROR_LITERAL.finditer(text):
            code = match.group(1)
            total += 1
            seen.add(code)
            rel = path.relative_to(APP_DIR.parent)
            if not code:
                offenders.append(f"{rel}: 空字符串码（前端拿不到 code，兜底会失效）")
            elif not CODE_RE.match(code):
                offenders.append(f"{rel}: 「{code}」不是大写下划线格式")
            elif code.startswith(ROUTE_MISSING_PREFIX):
                offenders.append(
                    f"{rel}: 「{code}」占用了路由级前缀 —— "
                    f"巡检会把这条业务拒绝判成「路由没挂」"
                )
    assert total > 200, f"只扫到 {total} 个 ApiError 调用点，正则可能失效了"
    assert len(seen) > 100, f"只解析出 {len(seen)} 个不同码，正则可能失效了"
    assert not offenders, "错误码不合规：\n" + "\n".join(offenders)


def test_business_code_not_reusing_route_prefix_by_convention(
    client: TestClient,
) -> None:
    """反向：真的打一个不存在的路径，拿到的一定是路由级码。

    这条与上一条互补：上一条证明"接口层不写 HTTP_"，这一条证明
    "框架层确实会写 HTTP_"。少了任何一条，前缀约定都是单边的。
    """
    resp = client.get("/api/v1/definitely-not-a-route-2026")
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "HTTP_404"
    assert is_route_missing_code(body["code"]) is True


def test_http_method_not_allowed_is_route_level(client: TestClient) -> None:
    """405 同属路由级：路径挂了但方法不对，也不是业务拒绝。"""
    resp = client.request("DELETE", "/api/v1/openapi.json")
    assert resp.status_code in {405, 404}
    assert is_route_missing_code(resp.json()["code"]) is True


def test_business_error_carries_code_and_message(client: TestClient) -> None:
    """业务异常：带非空 code + 中文 message，且不是路由级码。"""
    resp = client.get("/api/v1/auth/me")  # 未带 token
    assert resp.status_code == 401
    body = resp.json()
    assert body["code"], "错误体缺 code，前端 ApiRequestError 会拿不到判定依据"
    assert body["message"], "错误体缺 message，界面只能显示通用兜底文案"
    assert is_route_missing_code(body["code"]) is False


def test_validation_error_uses_its_own_code(client: TestClient) -> None:
    """422 是独立一族：既不是业务拒绝，也不是路由级。"""
    resp = client.post("/api/v1/auth/login", json={})
    assert resp.status_code == 422
    body = resp.json()
    assert body["code"] == VALIDATION_ERROR_CODE
    assert is_route_missing_code(body["code"]) is False
    # 校验失败必须点名到字段，否则用户不知道改哪个
    assert body["detail"]["fields"], "422 没给出字段级原因"


def test_unhandled_exception_returns_standard_body(client: TestClient) -> None:
    """未捕获异常也必须返回**标准错误体**（2026-12-10 验收补）。

    ## 为什么这条重要

    没有兜底处理器时，FastAPI 返回**纯文本** `Internal Server Error`：
    没有 `code`、没有 `message`。前端 `http.ts` 于是显示
    「网络异常，请稍后重试」——**误导**（网络没问题，是服务端崩了），
    并把 `code` 兜底成 `HTTP_500`，与 B4 定的「`HTTP_` = 路由没挂」语义冲突。

    修法见 `app/core/errors.py` 的 `_unhandled_error_handler`。
    这里通过临时往 app 上加一条会抛异常的路由来验证 —— 不依赖任何现有端点，
    也就不会因为某个端点将来被修好而让这条测试失效。
    """
    from fastapi import FastAPI

    from app.core.errors import register_exception_handlers

    probe = FastAPI()
    register_exception_handlers(probe)

    @probe.get("/boom")
    def _boom() -> None:
        raise RuntimeError("故意抛的，测试用")

    from fastapi.testclient import TestClient as TC

    # `raise_server_exceptions=False` 是关键：默认 True 时 TestClient 会把
    # 服务端异常**重新抛给测试进程**，于是永远看不到「返回了什么」。
    # 这条测试要验的正是"响应体长什么样"，必须关掉它。
    with TC(probe, raise_server_exceptions=False) as c:
        r = c.get("/boom")

    assert r.status_code == 500
    body = r.json()
    assert body["code"] == "INTERNAL_ERROR", (
        f"未捕获异常没有走兜底处理器（body={body}）—— "
        f"前端会显示「网络异常」并把 code 兜底成 HTTP_500"
    )
    assert body["message"], "500 也要给人能读的提示"
    # 不许把内部细节漏给前端
    raw = r.text
    for leak in ("Traceback", "RuntimeError", "app/core", ".py"):
        assert leak not in raw, f"500 响应里泄露了内部信息：{leak}"
    # 必须是可以序列化的 JSON（纯文本会让前端 body===undefined）
    assert r.headers["content-type"].startswith("application/json")


@pytest.mark.parametrize("path", ["/api/v1/auth/me", "/api/v1/definitely-not-a-route-2026"])
def test_every_error_response_has_code(client: TestClient, path: str) -> None:
    """产物层判据：**任何**错误响应都必须带 `code`。

    前端 `ApiRequestError` 用 `code` 决定提示文案与是否跳登录；
    缺了就只剩一句"请求失败"，用户与我们都没法判断下一步。
    """
    resp = client.get(path)
    assert resp.status_code >= 400
    body = resp.json()
    assert "code" in body and body["code"], f"{path} 的错误响应缺 code：{body}"
