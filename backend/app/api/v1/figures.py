"""科研绘图的导出加工（B5-11 / B5-12）。

## 为什么 PNG 要过一遍后端

浏览器的 `canvas.toDataURL('image/png')` **无法写入物理尺寸信息**。
PNG 的 pHYs 块（像素密度）不在 Canvas API 的暴露范围内 ——
导出的 PNG 在 Photoshop / Word / 期刊投稿系统里显示的一律是 72 dpi，
即使用户在界面上选了 300 dpi、像素数也确实够。

后果很具体：期刊要求「300 dpi 以上」，编辑部用工具一查是 72 dpi，
直接退修；而学生看着文件属性里的「2102×1182 像素」觉得没问题。

Pillow 写这个字段只有一行（`im.save(buf, "PNG", dpi=(dpi, dpi))`），
所以加工放后端。**不做任何重采样**：像素数由前端按物理尺寸算好，
后端只补元数据 —— 重采样会让线条变模糊，那是画质问题。

## SVG 不需要走这里

SVG 是矢量，没有 dpi 概念（尺寸写在 `width`/`height` 属性里，
单位可以是 mm）。所以 SVG 导出纯前端完成，见 `useFigureIO.exportSvg`。
"""

from __future__ import annotations

import io
import logging

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/figures", tags=["科研绘图"])

#: 单文件上限。2102×1182 的 300dpi PNG 约 300KB；600dpi 双栏约 1.5MB。
#: 10MB 足够，再大说明前端把尺寸算错了（或有人直接调接口传别的图）。
MAX_BYTES = 10 * 1024 * 1024

#: 允许的 dpi 范围。低于 72 没意义，高于 1200 是手滑。
MIN_DPI = 72
MAX_DPI = 1200


@router.post(
    "/export/png",
    summary="给导出的 PNG 写入物理尺寸（B5-11）",
    response_class=Response,
)
async def stamp_png_dpi(
    file: UploadFile = File(..., description="前端 canvas 导出的 PNG 字节"),
    dpi: int = Form(..., description="要写入的物理分辨率，通常 300 或 600"),
    current_user: User = Depends(get_current_user),
) -> Response:
    """把 PNG 的 pHYs 块改写成指定 dpi，**不重采样**。

    ## 为什么校验「是不是真的 PNG」

    这个接口把用户上传的字节原样交回（只改元数据）。不校验的话，
    它就成了一个「任意文件上传 + 回显」的通道 —— 把 HTML 传进来、
    再让别人下载，就是存储型 XSS 的经典构造。
    所以这里读前 8 个字节比对 PNG magic，不符就 422。

    ## 为什么读 PNG 头而不是用 Pillow 的 `verify`

    `verify()` 要把整个文件解一遍，10MB 的图会占几百毫秒且吃内存。
    只需确认「是 PNG」这一个事实，magic 足够；真正的解码交给
    `Image.open` —— 它失败时会抛 `UnidentifiedImageError`，那也是 422。
    """
    from PIL import Image, UnidentifiedImageError

    if dpi < MIN_DPI or dpi > MAX_DPI:
        raise ApiError(422, "DPI_OUT_OF_RANGE", f"dpi 要在 {MIN_DPI}–{MAX_DPI} 之间（收到 {dpi}）")

    data = await file.read()
    if len(data) == 0:
        raise ApiError(422, "EMPTY_FILE", "收到的文件是空的")
    if len(data) > MAX_BYTES:
        raise ApiError(
            413,
            "FILE_TOO_LARGE",
            f"文件超过 {MAX_BYTES // 1024 // 1024} MB。前端按物理尺寸算出的像素不该这么大",
        )
    # PNG magic：89 50 4E 47 0D 0A 1A 0A
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ApiError(
            422,
            "NOT_A_PNG",
            "只接受 PNG。SVG 与 JPEG 不需要写 dpi（矢量本身的尺寸就是物理尺寸）",
        )

    try:
        image = Image.open(io.BytesIO(data))
        # 转成 RGBA 会改像素；只有带透明通道的图需要保留 alpha，
        # 其余保持原模式 —— 这里不调 convert，直接原样保存
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", dpi=(dpi, dpi))
    except UnidentifiedImageError as error:
        raise ApiError(
            422, "CORRUPT_PNG", "这个文件头看着像 PNG，但内容解不开（可能传输中被截断）"
        ) from error
    except OSError as error:
        raise ApiError(422, "PNG_SAVE_FAILED", f"写 dpi 失败：{error}") from error

    logger.info(
        "绘图导出写 dpi：user=%s dpi=%s 入=%s 字节 出=%s 字节",
        current_user.id,
        dpi,
        len(data),
        buffer.tell(),
    )
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={
            # `attachment` + `nosniff`：这个响应会把用户上传的内容回显出去，
            # 必须禁止浏览器按内容猜类型（否则 PNG 里夹 HTML 会被当页面执行）
            "Content-Disposition": 'attachment; filename="figure.png"',
            "X-Content-Type-Options": "nosniff",
        },
    )
