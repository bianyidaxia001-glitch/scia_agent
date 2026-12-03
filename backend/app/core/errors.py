"""统一业务异常与错误响应格式。

对外错误体固定为：{"code": "...", "message": "...", "detail": {...}|null}
其中 message 为中文提示，可直接展示给最终用户。
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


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
            "VALIDATION_ERROR",
            "请求参数校验失败",
            {"fields": fields},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return error_response(
            exc.status_code,
            f"HTTP_{exc.status_code}",
            str(exc.detail) if exc.detail else "请求处理失败",
        )
