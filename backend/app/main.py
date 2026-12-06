"""FastAPI 应用入口。"""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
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
BACKEND_PREFIXES = ("/api", "/docs", "/redoc", "/openapi.json", "/healthz", "/readyz", "/assets", "/storage")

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

        relative = path.lstrip("/")
        target = self.dist_dir / relative
        served_file = bool(relative) and target.is_file()
        body = target.read_bytes() if served_file else self.index_file.read_bytes()
        # 命中真实文件时按其扩展名给 MIME（favicon / logo / 字体等），否则一律 index.html
        ext = target.suffix.lower() if served_file else ".html"
        content_type = STATIC_MIME.get(ext, "application/octet-stream" if served_file
                                       else "text/html; charset=utf-8")
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", content_type.encode()),
                        (b"content-length", str(len(body)).encode())],
        })
        await send({"type": "http.response.body", "body": body})


def _mount_frontend(app: FastAPI) -> bool:
    """把前端构建产物挂到根路径，返回是否挂载成功。

    为什么需要：前端所有请求都用相对路径 `/api/v1`（见 src/api/http.ts 的 baseURL），
    因此只要和 API 同源就无需任何改动。演示机上不应该要求装 Node 再 `npm install`，
    直接把 dist 交给后端托管，学长双击一个脚本即可打开完整界面。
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

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="面向研究生课题组的科研辅助 Agent 系统（RAG 知识库 + 多智能体协作）",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url=f"{settings.API_V1_PREFIX}/openapi.json",
        # 中文优先：所有 JSON 响应显式声明 UTF-8，规避客户端按 Latin-1 解码
        default_response_class=UTF8JSONResponse,
        lifespan=_lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 统一错误响应格式（含业务异常与参数校验错误）
    register_exception_handlers(app)

    # 探针不挂版本前缀，便于 K8s / 负载均衡直接探测
    app.include_router(health_router)
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    # 必须最后挂载：SPA 兜底路由是 /{full_path:path}，会吃掉所有未匹配路径，
    # 若先于 API 注册，/api/v1/... 与 /docs 都会被它拦走。
    _mount_frontend(app)

    logger.info("应用初始化完成：env=%s version=%s", settings.ENV, settings.APP_VERSION)
    return app


app = create_app()
