"""统一业务异常与错误响应格式。

对外错误体固定为：{"code": "...", "message": "...", "detail": {...}|null}
其中 message 为中文提示，可直接展示给最终用户。

## 两类错误码（2026-12-09 B4 定稿）

`code` 不是给人看的装饰，**巡检脚本靠它区分「路由没挂」和「业务拒绝」**
（见 `_工作区/_smoke_param_get.py` 与 `docs/巡检_20261209.md`）。所以它有两族：

| 族 | 形式 | 谁产生 | 巡检怎么看 |
|---|---|---|---|
| **业务码** | `TOKEN_INVALID` / `REVIEW_NOT_FOUND` | 接口层显式 `raise ApiError(...)` | 正常拒绝，**不算缺陷** |
| **路由级码** | `HTTP_404` / `HTTP_405` | 框架抛出、由 `_http_error_handler` 统一包装 | **路由没挂**，真缺陷 |

判据是**前缀**：`HTTP_` 开头的一律是路由级，业务码**不许**用这个前缀
（`tests/test_error_codes.py` 有静态扫描守着，321 个调用点目前 0 违规）。

为什么要写成常量：这个约定原本只存在于两个巡检脚本的 `set` 里。
有人在接口里手写一个 `"HTTP_404"` 当业务码，巡检会把它判成"路由没挂" ——
**一个假的 P0**，而排查方向会完全错（去查部署、去重启进程）。
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

#: 路由级错误码前缀。业务码**禁止**使用（见模块 docstring 的两族说明）。
ROUTE_MISSING_PREFIX = "HTTP_"

#: 参数校验失败的码。固定值，不随 starlette 版本变。
VALIDATION_ERROR_CODE = "VALIDATION_ERROR"


def route_missing_code(status_code: int) -> str:
    """路由级错误码：`HTTP_<status>`。

    **唯一**生产处是下面的 `_http_error_handler`。接口层不要调它 ——
    业务拒绝要用具名业务码（`*_NOT_FOUND` / `*_INVALID` 等）。
    """
    return f"{ROUTE_MISSING_PREFIX}{status_code}"


def is_route_missing_code(code: str) -> bool:
    """巡检脚本用的判据（后端与 `_工作区` 的脚本共用同一口径）。

    注意判的是**前缀**，不是具体值：`HTTP_404`（路由没挂）与
    `HTTP_503`（依赖不可用）都算"不是业务拒绝"，都不该被当成权限问题。
    """
    return code.startswith(ROUTE_MISSING_PREFIX)


class ApiError(Exception):
    """业务异常：由接口层抛出，统一转换为标准错误响应。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        detail: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail
        # `headers` 是 2026-12-03 加的：429 限流要带 `Retry-After`（RFC 9110 §10.2.3），
        # 这是标准头，客户端与网关都认；只把秒数塞进 body 的话，
        # 中间的反向代理与 SDK 的自动重试逻辑都读不到。
        self.headers = headers


def error_response(
    status_code: int,
    code: str,
    message: str,
    detail: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """构造标准错误响应（显式声明 UTF-8，保证中文提示不乱码）。"""
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message, "detail": detail},
        media_type="application/json; charset=utf-8",
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """注册全局异常处理器，保证错误体格式一致。"""

    @app.exception_handler(ApiError)
    async def _api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
        return error_response(
            exc.status_code, exc.code, exc.message, exc.detail, exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # 精简校验错误，避免把内部结构直接暴露给前端
        fields = [
            {
                "field": ".".join(str(part) for part in err.get("loc", [])[1:]),
                "reason": err.get("msg", ""),
            }
            for err in exc.errors()
        ]
        return error_response(
            # 422 直接使用字面量：不同 starlette 版本对该常量的命名不一致
            422,
            VALIDATION_ERROR_CODE,
            "请求参数校验失败",
            {"fields": fields},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return error_response(
            exc.status_code,
            # **这里是路由级码的唯一生产处**（B4）。接口层不要手写 `HTTP_xxx`：
            # 那会让巡检把一次业务拒绝判成"路由没挂"，排查方向整个错。
            route_missing_code(exc.status_code),
            str(exc.detail) if exc.detail else "请求处理失败",
        )
