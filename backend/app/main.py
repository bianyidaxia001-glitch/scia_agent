"""FastAPI 应用入口。"""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

# 导入模型包，保证 ORM 元数据在应用启动时完成注册。
# 这里显式取一个属性，既让「确实需要这个导入」对人和 linter 都一目了然，
# 也避免被自动格式化工具当成无用导入挪位置或删掉。
import app.models
from app.api.health import router as health_router
from app.api.v1.router import api_router
from app.core.config import PROJECT_ROOT, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import setup_logging
from app.core.responses import UTF8JSONResponse

_ORM_MODELS_READY = bool(app.models)

logger = logging.getLogger(__name__)

# 前端构建产物目录（vite build 输出）。存在则由后端直接托管，
# 使「单端口同源」部署成立：演示时只需启动一个进程、只有一个地址。
# 可用环境变量 FRONTEND_DIST 覆盖：部署到反代子路径时，前端要用 --base=/xxx/ 重新构建，
# 产物落在另一个目录（如 frontend/dist-server），不改代码即可切换。
FRONTEND_DIST = Path(os.environ.get("FRONTEND_DIST") or (PROJECT_ROOT / "frontend" / "dist"))

# 这些前缀永远属于后端，SPA 兜底不得插手（否则会出现「接口返回一段 HTML」的诡异现象）
#
# `/health` 也在里面（2026-12-10 复验补）：它不是真实路由，但**必须让它 404**。
# 不在白名单时 SPA 兜底会把它当纯前端路由，返回 `200 + text/html` 的 index.html ——
# 监控配在 `/health` 上会永远绿，数据库挂了也看不出来（典型的「健康检查假绿」）。
# 放进来之后它走正常路由匹配 → 404，失败是响的。真实探针是 `/healthz` 与 `/readyz`。
BACKEND_PREFIXES = (
    "/api", "/docs", "/redoc", "/openapi.json",
    "/health", "/readyz", "/assets", "/storage",
)

# 回退时按扩展名给出正确的 MIME：favicon、logo 这类静态资源若被标成 text/html，
# 浏览器会拒绝渲染（图标空白、SVG 直接当下载），因此不能一律写死 text/html。
STATIC_MIME = {
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".json": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".webmanifest": "application/manifest+json",
}


def _resolve_dist_file(dist_dir: Path, url_path: str) -> Path | None:
    """把 URL 路径映射成 dist 目录内的真实文件；越界、非法或不存在返回 None。

    ## 为什么必须做包含性校验（2026-12-10 复验收到的真实漏洞）

    原先这里是 `target = dist_dir / path.lstrip("/")` 然后直接 `read_bytes()`。
    只要请求 `/../../backend/.env`，拼出来的路径就跳出了 dist —— 实测返回
    **200 + `.env` 原文**（含 `SECRET_KEY`），无需登录。拿到 `SECRET_KEY` 就能
    签发任意用户的 JWT，等于整个认证体系绕过。

    正常的 HTTP 客户端与浏览器会把 `..` 规范化掉，但：
      - `curl --path-as-is` 不规范化；
      - 百分号编码（`..%2f..%2f`）不会被客户端规范化，Starlette 会先 unquote 再给我们；
      - 反代是否规范化取决于它的配置 —— **不能把安全性建立在别人的行为上**。

    `app/services/storage.py:resolve()` 早就写对了同一件事（`.resolve()` + 判断
    是否在 root 之下），这里是漏抄。两处现在是同一套判据。

    ## 为什么返回 None 而不是抛异常

    调用方有两种合法走向：命中文件就发它，没命中就回退 index.html（SPA 语义）。
    「越界」和「文件不存在」在**对外行为上必须一致**（都回退 index.html），
    否则越界探测会得到一个与普通 404 不同的信号（可用来枚举路径是否存在）。
    内部只记一条 warning，便于发现有人在扫。
    """
    relative = url_path.lstrip("/")
    if not relative:
        return None

    root = dist_dir.resolve()
    try:
        # NUL 字节、超长路径在 Windows 上可能抛 OSError/ValueError，一律当非法
        target = (root / relative).resolve()
    except (OSError, ValueError):
        logger.warning("拒绝非法的前端资源路径：%r", url_path)
        return None

    if target != root and root not in target.parents:
        logger.warning("拒绝越界的前端资源路径：%r -> %s", url_path, target)
        return None
    return target if target.is_file() else None


class SPAFallbackMiddleware:
    """单页应用兜底：纯前端路由（如 /library）返回 index.html 而不是 404。

    为什么用中间件而不是 `@app.get("/{full_path:path}")`：
    当前 FastAPI 版本会把通配路由放进「低优先级」集合，实测它会抢在
    `/api/v1/library/stats` 这类真实 GET 接口之前命中，导致接口返回 index.html
    （JSON 解析失败，前端整页报错）。中间件在路由匹配之后、404 返回之前介入，
    既不影响任何已注册接口，也不依赖注册顺序这种易碎假设。

    只在「路由未命中 + 浏览器发起 + 非后端前缀」时才回退，其余一律放行。
    """

    def __init__(self, app: ASGIApp, index_file: Path, dist_dir: Path) -> None:
        self.app = app
        self.index_file = index_file
        self.dist_dir = dist_dir

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path.startswith(BACKEND_PREFIXES):
            await self.app(scope, receive, send)
            return

        fell_through = False

        async def send_wrapper(message: dict) -> None:
            nonlocal fell_through
            # 只有「路由没匹配上」的 404 才回退；接口自身返回的 404 不能改写
            if message["type"] == "http.response.start" and message["status"] == 404:
                fell_through = True
                return
            if fell_through:
                return
            await send(message)

        await self.app(scope, receive, send_wrapper)
        if not fell_through or not self.index_file.exists():
            if fell_through:
                # 前端产物缺失：如实返回 404，不要伪造成功
                await send({"type": "http.response.start", "status": 404,
                            "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body",
                            "body": b'{"detail":"Not Found"}'})
            return

        target = _resolve_dist_file(self.dist_dir, path)
        served_file = target is not None
        body = target.read_bytes() if target is not None else self.index_file.read_bytes()
        # 命中真实文件时按其扩展名给 MIME（favicon / logo / 字体等），否则一律 index.html
        ext = target.suffix.lower() if target is not None else ".html"
        content_type = STATIC_MIME.get(ext, "application/octet-stream" if served_file
                                       else "text/html; charset=utf-8")
        headers = [(b"content-type", content_type.encode()),
                   (b"content-length", str(len(body)).encode())]
        # index.html 不许缓存（2026-12-10 复验补）：它引用的是带指纹的 js，
        # 一旦被缓存住，发版后浏览器仍加载旧入口 → 白屏且控制台报「找不到旧 chunk」。
        # 带指纹的 /assets/* 走 StaticFiles（不经过这里），仍可长缓存。
        if not served_file:
            headers.append((b"cache-control", b"no-store"))
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def _mount_frontend(app: FastAPI) -> bool:
    """把前端构建产物挂到根路径，返回是否挂载成功。

    为什么需要：前端所有请求都用相对路径 `/api/v1`（见 src/api/http.ts 的 baseURL），
    因此只要和 API 同源就无需任何改动。演示机上不应该要求装 Node 再 `npm install`，
    直接把 dist 交给后端托管，需求方双击一个脚本即可打开完整界面。
    """
    index_file = FRONTEND_DIST / "index.html"
    if not index_file.exists():
        logger.info("未发现前端构建产物（%s），仅以纯 API 模式运行", FRONTEND_DIST)
        return False

    # /assets 下是带指纹的 js/css，可以长期强缓存
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    app.add_middleware(SPAFallbackMiddleware, index_file=index_file, dist_dir=FRONTEND_DIST)
    logger.info("已托管前端构建产物：%s", FRONTEND_DIST)
    return True


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """启停内置定时调度（2026-11-27）。

    ## 为什么放在 lifespan 而不是 create_app 里直接起线程

    `create_app()` 会被测试大量调用（每个用例一个 TestClient）。
    在那里起线程意味着测试会各自拖一条后台线程去扫真实数据库 —— 即使
    数据库是内存库，也会产生难以归因的日志与竞态。

    放 lifespan 并且**由配置开关控制**，两条底线都守住：
    测试默认关（`SCHEDULER_ENABLED=false`），演示环境在 `.env` 里打开。

    ## 为什么用 try/finally 停

    不 stop 的话，热重载（uvicorn --reload）每次重启都会多留一条线程，
    十几轮之后就是"同一批关键词组被十几条线程同时扫"。
    """
    settings = get_settings()
    scheduler_handle = None
    if settings.SCHEDULER_ENABLED:
        from app.tasks.local_scheduler import get_local_scheduler

        scheduler_handle = get_local_scheduler()
        scheduler_handle.start()
    else:
        logger.info("内置定时调度未启用（SCHEDULER_ENABLED=false）")

    # 任务扫尾（B2-6）：BackgroundTasks 与进程同生共死，重启 = 任务消失，
    # 但库里 status 还是 running。不扫尾的话前端会一直轮询一个永不结束的任务，
    # 而用户没法重试（同一个 job 已是终态）。扫一次，给出可操作的提示。
    try:
        from app.services.job_runner import reap_orphans

        reaped = reap_orphans()
        if reaped:
            logger.warning("上次退出时有 %s 个任务被中断，已标为失败", reaped)
    except Exception:  # noqa: BLE001 - 扫尾失败不能阻止应用启动
        logger.exception("任务扫尾失败（不影响启动）")

    try:
        yield
    finally:
        if scheduler_handle is not None:
            scheduler_handle.stop()
            logger.info("内置定时调度已随应用停止：%s", scheduler_handle.stats())


def create_app() -> FastAPI:
    """应用工厂：便于测试中按需创建独立实例。"""
    settings = get_settings()
    settings.validate_runtime()
    # 传 settings 才能把 API Key 等敏感值挂上脱敏过滤器；
    # 日志目录默认 backend/logs，可用 LOG_DIR 覆盖。
    setup_logging(settings.LOG_LEVEL, settings=settings)

    # 交互式文档的开关：生产关掉。判据是 ENV，不是 DEBUG —— 本项目没有 DEBUG 开关，
    # 而 ENV 在 validate_runtime() 里已经被校验过（prod 必须给强 SECRET_KEY）。
    _docs_enabled = settings.ENV != "prod"

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="面向研究生课题组的科研辅助 Agent 系统（RAG 知识库 + 多智能体协作）",
        # 交互式文档只在非生产环境开放（2026-12-10 复验补）。
        # 生产开着 `/docs` 等于把 248 个路径、全部请求/响应 schema、错误码
        # 摊开给任何能访问到的人 —— 侦察成本几乎为零。前端是构建好的静态产物，
        # 运行期不需要 openapi.json。
        docs_url="/docs" if _docs_enabled else None,
        redoc_url="/redoc" if _docs_enabled else None,
        openapi_url=f"{settings.API_V1_PREFIX}/openapi.json" if _docs_enabled else None,
        # 中文优先：所有 JSON 响应显式声明 UTF-8，规避客户端按 Latin-1 解码
        default_response_class=UTF8JSONResponse,
        lifespan=_lifespan,
    )

    # ------------------------------------------------------------------
    # 中间件顺序（2026-12-10 复验修 —— 顺序错了等于没加）
    #
    # Starlette 的 `add_middleware` 是 **insert(0)**：**后加的在外层**。
    # 从外到内的目标栈：安全头 → CORS → SPA 兜底 → 路由。
    #
    # 为什么安全头必须在 SPA 兜底**外层**：SPA 兜底是**自己 `send()` 造响应**的，
    # 完全不经过内层中间件。上一版把 `_mount_frontend(app)` 放在最后（= 最外层），
    # 于是 `/`、`/index.html`、`/library` 这些**真正的页面**一个安全头都没有，
    # 只有 JSON 接口有 —— 防护恰好装在了不需要的地方（CSP 的价值就在 HTML 上）。
    #
    # 所以顺序必须是：先挂 SPA 兜底（内层）→ 再 CORS → 最后安全头（外层）。
    # 别再把它挪到 `include_router` 后面 —— 那是上一版的位置，会重新变成假防护。
    # ------------------------------------------------------------------
    _mount_frontend(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 安全响应头（2026-12-10 验收补）
    #
    # 原先全站一个都没有。最直接的两个后果：
    #   ① 可被任意站点用 iframe 嵌入 → 点击劫持（用户以为在点别的按钮）；
    #   ② token 存在 localStorage（无法 httpOnly），一旦出现 XSS，
    #      没有 CSP 这道第二防线，可以直接把会话读走。
    #
    # **为什么放在应用层而不只放 nginx**：
    # 本地开发（8000 直连）与 `docker compose` 两条路径都会经过这里；
    # 只配 nginx 的话，开发环境与直连部署一点保护都没有。
    # nginx 层再加一遍是冗余的（同名头以应用层为准），所以只在这里做。
    #
    # CSP 用 **Report-Only 之外的白名单式**：本项目前端不用 CDN、不用内联 script
    # （Vite 产物是外部 JS），所以 `script-src 'self'` 不会误伤。
    # `style-src` 必须带 `'unsafe-inline'` —— Element Plus 会注入行内样式
    # （弹窗定位、滑块宽度），禁掉会导致整个 UI 错位。
    @app.middleware("http")
    async def _security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        headers = response.headers
        # 禁止被 iframe 嵌入（同源除外：本项目的 SVG 预览用 blob: 内嵌，走同源）
        headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        # 禁止浏览器按内容猜类型 —— 附件下载端点已单独设过，这里覆盖全站
        headers.setdefault("X-Content-Type-Options", "nosniff")
        # 不把完整 URL（可能含 document id）带给第三方
        headers.setdefault("Referrer-Policy", "same-origin")
        # 最小权限：只保留确实用到的能力（剪贴板、blob 下载）
        headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        # 接口响应不许被任何环节缓存（2026-12-10 复验补）。
        # 这些 body 里是未发表的研究数据、审稿意见、学生名单；
        # 共享电脑上"后退"或中间缓存留存一份都不合适。附件下载端点自己声明了
        # `Content-Disposition`，同样不该被缓存，统一在这里加。
        if request.url.path.startswith(settings.API_V1_PREFIX):
            headers.setdefault("Cache-Control", "no-store")
        headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            # blob: 给 PDF / SVG 预览；data: 给内联小图标
            "img-src 'self' data: blob:; "
            # font-src 必须显式写 `data:`（2026-12-13 修）。
            # 不写这一条时它会回退到 `default-src 'self'`，把 **KaTeX 的数学字体**
            # 全部拦掉 —— 那些 woff2 小于 Vite 的 inlineLimit，被内联成
            # `data:font/woff2;base64,…`。表现是控制台一条
            # `error Loading the font 'data:font/woff2;base64,…'`，
            # **公式仍能显示（回退到系统字体），所以截图看不出来**，
            # 但符号字形会错（积分号、上下标、括号大小）。
            "font-src 'self' data:; "
            "media-src 'self' blob:; "
            # Element Plus 注入行内样式，必须放行
            "style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; "
            # axios 请求本域 API；不允许第三方。
            # blob: 必须放行（2026-12-21 端到端实测）：pdf.js 的 worker 用 XHR/fetch
            # 去取「PDF 原文」模式的 blob: URL，只写 'self' 时被拦，页面报
            # 「无法显示这份 PDF：Unexpected server response (0)…」、
            # 控制台是 CSP connect-src 违规 —— 单端口部署（start-demo / 交付包）
            # 下 PDF 原文整块打不开；dev（5173）没有 CSP 所以此前走查全绿、没暴露。
            "connect-src 'self' blob:; "
            # 禁止被嵌入（与 X-Frame-Options 双保险，现代浏览器优先看这条）
            "frame-ancestors 'self'; "
            "base-uri 'self'; "
            "form-action 'self'",
        )
        return response

    # 统一错误响应格式（含业务异常与参数校验错误）
    register_exception_handlers(app)

    # 探针不挂版本前缀，便于 K8s / 负载均衡直接探测
    app.include_router(health_router)
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    # SPA 兜底已在上面（`_mount_frontend(app)`）挂过了 —— 它必须是最内层中间件，
    # 否则自己 send 的响应拿不到安全头。**不要在这里再挂一次**（会多一层，
    # 并且重新变成最外层，把 M1 那个坑踩回去）。

    # 配额规则自检**不在这里做**（2026-12-13 教训）。
    #
    # 第一版在这里调 `app.openapi()` 核对 `PATH_RULES` 是否匹配真实路径。
    # 它每次要为 258 个路径生成完整 JSON Schema，约 1.5 秒 ——
    # 而测试的 `client` fixture **每个用例都新建一个 app**，
    # 于是 3134 条用例白白多花约 20 分钟（全量从 5.5 分钟涨到 25 分钟）。
    #
    # 改成 `app.routes` 又不准：新版本 FastAPI 的 `include_router` 是惰性展开的，
    # `app.routes` 里只有 7 条（不含子路由），`api_router.routes` 里 path 是空串。
    #
    # 所以这个校验移到了独立脚本 `backend/scripts/check_quota_rules.py` ——
    # 手动/CI 跑，一次 1.5 秒无所谓；运行时零开销。
    # 与 `verify:routes` 是同一个思路：机械防线不一定要在启动路径上。

    logger.info("应用初始化完成：env=%s version=%s", settings.ENV, settings.APP_VERSION)
    return app


app = create_app()
