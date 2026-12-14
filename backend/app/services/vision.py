"""文献配图理解（B5）。

## 需求来源

11.15 会议需求方问「接入多模态的模型……应该是接多模态的」，
需求方同意并给了千问 + Ollama 两条路。决策 D-04 定为两套都做。

## 为什么先做「文献配图问答」而不是通用聊天传图

项目已经有 `pdf_images.py`，能把 PDF 原文里的图抠出来并在页面上展示。
在这张图旁边加一句「问 AI」，是**现成入口**，不用新造页面；
而且「看懂论文里的曲线和形貌图」是读文献时真实存在的痛点。
（决策记录里 A 方案）

## 落点是关键

通用的「聊天框传图」最像 ChatGPT，但离科研场景远，容易被问「这算科研辅助吗」。
对着一张具体的论文插图问「这条曲线的拐点在哪」，一句话就能说清价值。
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path

from app.core.errors import ApiError
from app.services import storage
from app.services.llm import LLMError, chat_vision
from app.services.llm_providers import vision_model_name

logger = logging.getLogger(__name__)

# 常见图片后缀 → MIME。不认的按 png 处理（storage 里的图基本都是 png/jpg）
_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

# 单张图的上限。base64 会让体积涨 1/3，10 MB 原图 → 13 MB 请求体，
# 再大容易触发网关超时，也没必要（论文插图 2-3 MB 已经足够清晰）。
MAX_IMAGE_BYTES = 10 * 1024 * 1024

SYSTEM = (
    "你是科研文献阅读助手，擅长解读学术论文中的插图。"
    "用户会给你一张论文里的图，并可能附带问题。"
    "回答要求："
    "1. 先一句话说清这张图是什么（图类型 + 横纵轴/主体）；"
    "2. 再讲关键信息：趋势、极值、拐点、分组差异，有数字就说数字；"
    "3. 如果图里有文字或标注，读出来但不臆造；"
    "4. **看不清就直说看不清，不要编造数值或结论**；"
    "5. 用中文，简洁分点，不要客套。"
)


def _resolve(image_key: str) -> Path:
    try:
        path = storage.resolve(image_key)
    except storage.StorageError as exc:
        raise ApiError(400, "INVALID_IMAGE_KEY", "图片标识不合法") from exc
    if not path.is_file():
        raise ApiError(404, "IMAGE_MISSING", "图片文件不存在，可能已被清理")
    size = path.stat().st_size
    if size > MAX_IMAGE_BYTES:
        raise ApiError(
            400,
            "IMAGE_TOO_LARGE",
            f"图片 {size / 1048576:.1f} MB，超过 10 MB 上限",
        )
    if size == 0:
        raise ApiError(400, "IMAGE_EMPTY", "图片是空文件")
    return path


async def ask_about_image(image_key: str, question: str | None) -> dict:
    """就一张图提问，返回 (答复, 模型名, 图片大小)。

    问题留空时用默认问法 —— 不强制用户先想好问什么，
    点开就能看到「这张图讲了什么」，降低使用门槛。
    """
    path = _resolve(image_key)
    data = path.read_bytes()
    mime = _MIME.get(path.suffix.lower(), "image/png")
    b64 = base64.b64encode(data).decode("ascii")

    q = (question or "").strip()
    prompt = q or "请解读这张论文插图：它展示的是什么，关键结论是什么。"

    try:
        answer, model = await chat_vision(
            system=SYSTEM,
            prompt=prompt,
            image_b64=b64,
            image_mime=mime,
        )
    except LLMError as exc:
        # 未配置/网络问题给 503，让前端能区分「服务没开」和「问错了」
        status = {"not_configured": 503}.get(exc.kind, 502)
        raise ApiError(
            status,
            "VISION_FAILED",
            f"图片理解失败：{exc}",
            {"how_to_fix": "检查 .env 里的 LLM_BASE_URL / LLM_MODEL 是否支持 image 输入"},
        ) from exc

    logger.info("图片理解完成 key=%s model=%s 答复 %d 字", image_key[:40], model, len(answer))
    return {
        "answer": answer,
        "model": model,
        "image_bytes": len(data),
        "question": prompt,
        "disclaimer": "答复由模型根据图像生成，数值与结论请对照原文核对",
    }


def capabilities() -> dict:
    """这份图能问什么、有什么限制。前端用它渲染提示，避免用户传超大图才发现失败。"""
    from app.core.config import get_settings

    settings = get_settings()
    # 报**真实会用的**模型（`get_vision_provider()` 取第一个支持视觉的），
    # 不是 `settings.LLM_MODEL` —— 后者是旧单模型配置，配了 LLM_PROVIDERS 后会对不上，
    # 出现「自述 deepseek-flash、答复标 qwen3.7-plus」。
    return {
        "available": settings.llm_configured,
        "model": vision_model_name() or "",
        "max_image_mb": MAX_IMAGE_BYTES // 1048576,
        "supported_formats": sorted({v.split("/")[1] for v in _MIME.values()}),
        "note": "当前模型需支持 image 输入。deepseek-flash 实测可用；deepseek-v4-pro 仅支持文本。",
    }
