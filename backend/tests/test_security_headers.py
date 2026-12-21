"""安全响应头与越权防护面（2026-12-10 验收补）。

## 原先一个安全头都没有

应用层与两个 nginx 配置里都没有 `X-Frame-Options` / `CSP` / `nosniff`。
最直接的两个后果：

1. **点击劫持**：任意站点可以把本系统用 iframe 嵌进去，
   用户以为自己在点别的按钮，实际点的是"删除文献"；
2. **XSS 没有第二道防线**：token 存 `localStorage`（无法 httpOnly），
   一旦出现 XSS 就能直接把会话读走。CSP 不能阻止 XSS 发生，
   但能拦住"注入的 script 执行"这一步。

## 为什么这条测试写在服务层而不是"截图看有没有"

头部是**行为契约**，`curl -D -` 就能验；截图看不见它。
用 TestClient 打一次真实请求，断言头存在 —— 谁删掉了中间件就会红。

## 不验什么

不验 CSP 是否"够紧"。那要看前端实际用了哪些能力（blob 预览、行内样式），
已经在 `main.py` 的注释里逐项写了理由。这里的判据是
**「这几个必备的头都在」+「值不是明显失效的」**。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

#: 必须存在的头（缺一个就有明确后果，见下）
REQUIRED = {
    "x-frame-options": "禁止被 iframe 嵌入（点击劫持）",
    "x-content-type-options": "禁止按内容猜类型（nosniff）",
    "referrer-policy": "不把完整 URL 带给第三方",
    "content-security-policy": "XSS 的第二道防线",
    "permissions-policy": "关掉用不到的浏览器能力",
}


@pytest.mark.parametrize("path", ["/healthz", "/api/v1/openapi.json"])
def test_security_headers_on_all_responses(client: TestClient, path: str) -> None:
    """成功响应也要带头 —— 不能只给 HTML 加。

    中间件挂在 ASGI 层，所以 JSON / 文件 / 前端静态资源一视同仁。
    只给 HTML 加的做法在 SPA 里等于没加（数据都是 XHR 拿的）。
    """
    r = client.get(path)
    assert r.status_code < 400
    missing = [h for h in REQUIRED if h not in r.headers]
    assert not missing, (
        "缺少安全响应头：" + "、".join(f"{h}（{REQUIRED[h]}）" for h in missing)
    )


def test_error_responses_also_carry_headers(client: TestClient) -> None:
    """错误响应同样要有 —— 否则攻击者可以专门挑报错路径做注入。"""
    r = client.get("/api/v1/definitely-not-a-route-2026")
    assert r.status_code == 404
    assert "x-content-type-options" in r.headers
    assert "content-security-policy" in r.headers


def test_frame_options_is_not_deny_entirely(client: TestClient) -> None:
    """`X-Frame-Options` 必须是 `SAMEORIGIN`，不能是 `DENY`。

    **为什么不能 DENY**：本项目的 PDF / SVG 预览走 `blob:` URL，
    某些浏览器会把它当作"非同源"嵌入。用 `DENY` 会让预览整块白屏 ——
    而那时页面不报错，只是空白，很难归因。

    `SAMEORIGIN` 已经挡住了跨站点击劫持（那才是威胁模型）。
    """
    r = client.get("/healthz")
    assert r.headers["x-frame-options"].upper() == "SAMEORIGIN"


def test_csp_allows_inline_styles_but_not_inline_scripts(client: TestClient) -> None:
    """CSP 的两条关键取舍。

    - `style-src` **必须**含 `'unsafe-inline'`：Element Plus 会注入行内样式
      （弹窗定位、滑块宽度），禁掉会让整个 UI 错位。
      这条写测试是为了防止"安全加固时顺手把它删掉"。
    - `script-src` **不许**含 `'unsafe-inline'`：那是 XSS 的主要通道，
      而本项目的 Vite 产物是外部 JS，根本不需要内联 script。
    """
    csp = client.get("/healthz").headers["content-security-policy"]

    style = next((d for d in csp.split(";") if d.strip().startswith("style-src")), "")
    script = next((d for d in csp.split(";") if d.strip().startswith("script-src")), "")

    assert style, f"CSP 里没有 style-src：{csp}"
    assert "'unsafe-inline'" in style, (
        "style-src 少了 'unsafe-inline' —— Element Plus 的行内样式会被拦，界面错位"
    )
    assert script, f"CSP 里没有 script-src：{csp}"
    assert "'unsafe-inline'" not in script, (
        "script-src 放了 'unsafe-inline' —— 等于给 XSS 开门，而本项目不需要内联 script"
    )


def test_csp_blocks_framing_by_third_party(client: TestClient) -> None:
    """`frame-ancestors 'self'` —— 现代浏览器看这条而不是 X-Frame-Options。"""
    csp = client.get("/healthz").headers["content-security-policy"]
    assert "frame-ancestors 'self'" in csp, f"CSP 缺少 frame-ancestors：{csp}"

def test_csp_allows_blob_in_connect_src_for_pdf_preview(client: TestClient) -> None:
    """`connect-src` 必须放行 `blob:`（2026-12-21 端到端实测补）。

    ## 为什么

    「PDF 原文」模式由 pdf.js 渲染：它把 /file 拿到的 PDF 包成 blob: URL，
    再由 worker 用 XHR/fetch 去取。CSP 的 `connect-src` 管的就是 fetch/XHR ——
    只写 `'self'` 时被拦，页面提示「无法显示这份 PDF：Unexpected server response (0)」，
    控制台是 `Connecting to 'blob:…' violates … connect-src 'self'`。

    ## 为什么此前没被发现

    后端安全头只对「由后端托管的页面」（单端口 8000 / 服务器部署）生效；
    日常走查和验收跑在 Vite dev（5173）上，那里没有这条 CSP。
    所以这个缺陷只在用户真正双击 start-demo 时出现。
    """
    csp = client.get("/healthz").headers["content-security-policy"]
    connect = next((d for d in csp.split(";") if d.strip().startswith("connect-src")), "")
    assert connect, f"CSP 里没有 connect-src：{csp}"
    assert "blob:" in connect, (
        f"connect-src 少了 blob: —— pdf.js 取 blob PDF 会被 CSP 拦，PDF 原文打不开：{csp}"
    )
    # 防回退：仍然不能放开到任意来源
    assert "*" not in connect and "http:" not in connect and "https:" not in connect, (
        f"connect-src 被放得太宽：{connect}"
    )


def test_csp_allows_data_fonts(client: TestClient) -> None:
    """CSP 必须显式放行 `data:` 字体（2026-12-13 修）。

    ## 为什么这条值得单独一个用例

    缺 `font-src` 时浏览器会回退到 `default-src 'self'`，而 KaTeX 的数学字体
    是**内联成 base64 的 woff2**（小于 Vite 的 assetsInlineLimit），
    于是每条 `@font-face` 都加载失败。

    ## 为什么它骗过了所有截图检查

    KaTeX 加载不到字体时**回退到系统字体继续渲染** —— 屏幕上有公式、不报错、
    不白屏，只是积分号与上下标的字形不对（大小、间距、括号高度）。
    控制台那条 `error Loading the font 'data:font/woff2;base64,…'`
    是唯一线索，而它出现在 papers 页、被当成"字体小问题"略过了半年。

    所以这条用例锁的是「**默认安全策略不要顺手把字体拦掉**」。
    """
    csp = client.get("/healthz").headers["content-security-policy"]
    font = next((d for d in csp.split(";") if d.strip().startswith("font-src")), "")
    assert font, (
        f"CSP 里没有 font-src —— 会回退到 default-src 'self'，"
        f"把 KaTeX 的 data: 内联字体全拦掉（公式字形错但不报错）：{csp}"
    )
    assert "data:" in font, (
        f"font-src 少了 data: —— 内联 base64 字体仍会被拦：{font}"
    )

