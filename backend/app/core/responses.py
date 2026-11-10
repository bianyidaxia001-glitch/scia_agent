"""统一响应类型。

FastAPI 默认 JSON 响应的 Content-Type 为 `application/json`（不带字符集）。
部分客户端（如 Windows PowerShell 5 的 Invoke-RestMethod、若干旧版 SDK）在缺少
charset 时会按 Latin-1 解码，导致中文变成乱码。本系统为中文优先，因此显式声明 UTF-8。
"""

from fastapi.responses import JSONResponse


class UTF8JSONResponse(JSONResponse):
    """显式声明 `charset=utf-8` 的 JSON 响应。"""

    media_type = "application/json; charset=utf-8"
