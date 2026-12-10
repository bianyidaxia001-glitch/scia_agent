"""SPA 兜底的三个安全/语义契约（2026-12-10 复验补）。

## 这份测试守的是什么

`SPAFallbackMiddleware` 是「路由没命中就发 index.html」的那层，它**自己拼路径读文件**。
三件事都容易写错，且**错了不会报错**：

1. **路径穿越**（真实漏洞，已修）：`dist_dir / path.lstrip("/")` 直接 `read_bytes()`，
   请求 `/../../backend/.env` 就能读到 `.env` 原文（含 `SECRET_KEY`）。
   拿到密钥可以签发任意用户的 JWT = 整个认证体系绕过。
2. **安全头失效**（真实漏洞，已修）：SPA 兜底自己 `send()` 造响应，不经过内层中间件。
   一旦它比安全头中间件更外层，`/`、`/library` 这些真正的页面一个头都没有，
   而 JSON 接口有 —— 防护恰好装在了不需要的地方。
3. **健康检查假绿**：`/health` 不是真实路由，若被兜底成 `200 + text/html`，
   监控配在它上面会永远绿。必须让它 404。

## 为什么测「不含某段字符串」而不是「状态码是 403」

越界和「文件不存在」在对外行为上**必须一致**（都回退 index.html）。
如果越界返回 403、普通 404 回退，攻击者就能用状态差异枚举哪些路径存在。
所以判据是「响应体里没有文件内容」，不是「状态码好看」。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import FRONTEND_DIST, _resolve_dist_file


# --------------------------------------------------------------------------
# 一、纯函数：路径解析（不依赖真实 dist，自己造目录）
# --------------------------------------------------------------------------


@pytest.fixture
def fake_dist(tmp_path: Path) -> Path:
    """一个最小的 dist 目录：index.html + 一个子目录里的资源。"""
    (tmp_path / "index.html").write_text("<html>INDEX</html>", encoding="utf-8")
    (tmp_path / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "app-abc123.js").write_text("console.log(1)", encoding="utf-8")
    # 在 dist 的**同级**放一个「秘密」，供越界用例读取
    (tmp_path.parent / "secret-of-sibling.txt").write_text("TOPSECRET", encoding="utf-8")
    return tmp_path


def test_normal_files_are_resolved(fake_dist: Path) -> None:
    """负向验证的对照组：合法路径必须命中，否则「拒绝越界」可能只是「全都拒绝」。"""
    assert _resolve_dist_file(fake_dist, "/index.html") == (fake_dist / "index.html").resolve()
    assert _resolve_dist_file(fake_dist, "/favicon.svg") == (fake_dist / "favicon.svg").resolve()
    assert _resolve_dist_file(fake_dist, "/assets/app-abc123.js") == (
        fake_dist / "assets" / "app-abc123.js"
    ).resolve()


@pytest.mark.parametrize(
    "url_path",
    [
        "/",
        "/../secret-of-sibling.txt",
        "/../../secret-of-sibling.txt",
        "/assets/../../secret-of-sibling.txt",
        "/assets/../index.html",  # 没越界，但也不是真实文件路径的一半 —— 见断言
    ],
)
def test_traversal_and_empty_paths_return_none(fake_dist: Path, url_path: str) -> None:
    """越界一律 None（= 回退 index.html，与「文件不存在」不可区分）。

    `/assets/../index.html` 这一条**没有越界**，resolve 之后就是 dist/index.html，
    属于合法命中 —— 所以它单独断言（见下），不在这里。
    """
    if url_path == "/assets/../index.html":
        pytest.skip("这条没有越界，真值见 test_normalized_inner_path_still_works")
    assert _resolve_dist_file(fake_dist, url_path) is None


def test_normalized_inner_path_still_works(fake_dist: Path) -> None:
    """`a/../b` 在 dist **内部**的写法不该被误杀（规范化后仍在 root 下）。

    区分「越界」和「只是写得绕」靠的是 resolve 后判断包含关系，
    不是「路径里有 `..` 就拒绝」—— 后者会把正常请求也挡掉。
    """
    assert _resolve_dist_file(fake_dist, "/assets/../index.html") == (
        fake_dist / "index.html"
    ).resolve()


def test_directory_is_not_served(fake_dist: Path) -> None:
    """目录本身不能当文件发（`is_file()` 判据）。"""
    assert _resolve_dist_file(fake_dist, "/assets") is None


def test_nul_byte_does_not_crash(fake_dist: Path) -> None:
    """NUL 字节在部分平台会抛 ValueError；必须当非法处理，不能 500。"""
    assert _resolve_dist_file(fake_dist, "/index.html\x00.png") is None


# --------------------------------------------------------------------------
# 二、端到端：真的打一次 HTTP
# --------------------------------------------------------------------------

_needs_dist = pytest.mark.skipif(
    not (FRONTEND_DIST / "index.html").exists(),
    reason="未构建前端产物（frontend/dist），SPA 兜底未挂载",
)


@_needs_dist
@pytest.mark.parametrize(
    "attack_path",
    [
        # 百分号编码的 `..` —— 客户端不会规范化，Starlette unquote 之后才到中间件。
        # 这是实测打通过的真实形态，必须留在用例里。
        "/..%2f..%2fbackend%2f.env",
        "/%2e%2e/%2e%2e/backend/.env",
        "/..%2f..%2fbackend%2fapp%2fmain.py",
    ],
)
def test_traversal_cannot_read_env_or_source(client: TestClient, attack_path: str) -> None:
    """**核心安全断言**：响应体里不能出现项目文件的内容。

    不验状态码（越界会回退 index.html，200 是预期），只验「没读出东西」。
    这两条字符串分别对应 `.env` 的键名与 `main.py` 的模块 docstring。
    """
    r = client.get(attack_path)
    body = r.content
    assert b"SECRET_KEY" not in body, f"{attack_path} 读出了 .env！"
    # bytes 字面量里不能写 `\u4e2d`（不是转义），所以从 str 编码过来
    assert "FastAPI 应用入口".encode() not in body, f"{attack_path} 读出了源码！"
    # 回退 index.html 时必须是 HTML，不能是 application/octet-stream
    if r.status_code == 200:
        assert "text/html" in r.headers.get("content-type", "")


@_needs_dist
def test_spa_routes_still_work(client: TestClient) -> None:
    """修穿越不能把 SPA 兜底本身弄坏 —— 纯前端路由仍要返回 index.html。"""
    for path in ("/", "/library", "/some/deep/frontend/route"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "text/html" in r.headers["content-type"], path


@_needs_dist
def test_security_headers_on_the_actual_page(client: TestClient) -> None:
    """**M1 回归**：安全头必须出现在 HTML 上，而不只是 JSON 上。

    这一条在修复前是红的：`/` 返回 200 但一个安全头都没有。
    判据用 `/`（根页面）而不是 `/healthz`，因为后者本来就是 JSON、从来没坏过 ——
    只测它等于没测。
    """
    for path in ("/", "/index.html", "/library"):
        r = client.get(path)
        assert r.status_code == 200, path
        missing = [
            h
            for h in (
                "x-frame-options",
                "x-content-type-options",
                "referrer-policy",
                "content-security-policy",
            )
            if h not in r.headers
        ]
        assert not missing, f"{path} 缺少安全头：{missing}"


@_needs_dist
def test_index_html_is_not_cacheable(client: TestClient) -> None:
    """index.html 引用带指纹的 js，缓存住会导致发版后白屏。"""
    r = client.get("/library")
    assert r.headers.get("cache-control") == "no-store"


# --------------------------------------------------------------------------
# 三、健康检查不能假绿
# --------------------------------------------------------------------------


def test_health_is_not_swallowed_by_spa_fallback(client: TestClient) -> None:
    """`/health` 不是真实路由，但**必须 404**。

    被兜底成 `200 + text/html` 的话，监控配在 `/health` 上会永远绿 ——
    数据库挂了、迁移没跑，它照样 200。真实探针是 `/healthz` / `/readyz`。
    """
    r = client.get("/health")
    assert r.status_code == 404, (
        "/health 返回了 200 —— 它被 SPA 兜底成 index.html 了，监控会假绿"
    )
    assert "text/html" not in r.headers.get("content-type", "")


@pytest.mark.parametrize("path", ["/healthz", "/readyz"])
def test_real_probes_still_work(client: TestClient, path: str) -> None:
    """对照组：真探针不能被上面的修复误伤。"""
    assert client.get(path).status_code == 200


# --------------------------------------------------------------------------
# 四、接口响应不许被缓存
# --------------------------------------------------------------------------


def test_api_responses_are_no_store(client: TestClient) -> None:
    """研究数据 / 审稿意见 / 学生名单不该被共享电脑上的缓存留存。"""
    r = client.get("/api/v1/openapi.json")
    assert r.headers.get("cache-control") == "no-store"
