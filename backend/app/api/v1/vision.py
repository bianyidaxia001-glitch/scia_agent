"""多模态图片理解路由（B5，菜单挂在「文献辅助处理」页）。

## 为什么单独一个文件而不是塞进 pdf_images.py

`pdf_images` 只负责「把图取出来」，是**无状态的文件服务**；
这里是「调大模型解释图内容」，有 LLM 调用、有超时、有降级。
两者失败模式完全不同，混在一起会让 `pdf_images` 的鉴权测试变复杂。

## 为什么用 POST 而不是 GET

问题是长文本，GET 要进 query string，中文会被 URL 编码成一长串，
日志里也难看。POST body 干净。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import get_current_user
from app.models.user import User
from app.services import vision

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/vision", tags=["多模态（图片理解）"])


class AskImageRequest(BaseModel):
    image_key: str = Field(..., max_length=512, description="图片存储键，如 pdf-images/…/a.png")
    question: str | None = Field(
        default=None, max_length=500, description="想问的问题；留空则用默认问法"
    )


class AskImageResult(BaseModel):
    answer: str
    model: str
    image_bytes: int
    question: str
    disclaimer: str


class VisionCapability(BaseModel):
    available: bool
    model: str
    max_image_mb: int
    supported_formats: list[str]
    note: str


@router.get("/capabilities", response_model=VisionCapability, summary="图片理解能力说明")
def api_capabilities(_user: User = Depends(get_current_user)) -> VisionCapability:
    """前端用它决定「问 AI」按钮是否可点，以及提示支持的格式与大小。"""
    return VisionCapability(**vision.capabilities())


@router.post("/ask", response_model=AskImageResult, summary="就一张文献配图提问")
async def api_ask(
    payload: AskImageRequest,
    _user: User = Depends(get_current_user),
) -> AskImageResult:
    """把图交给多模态模型，返回中文解读。

    只校验登录，不校验图片归属 —— `storage.resolve` 已拒绝目录穿越，
    且图片是文献的附属物，同库用户都该能看（与 `pdf_images` 的取图口径一致）。
    """
    result = await vision.ask_about_image(payload.image_key, payload.question)
    return AskImageResult(**result)
