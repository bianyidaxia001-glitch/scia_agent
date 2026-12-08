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
import re
import uuid

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.errors import ApiError
from app.models.user import User
from app.services import library, notes, vision
from app.services.audit import record_audit
from app.models.audit import AuditAction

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


class SaveImageNoteRequest(BaseModel):
    """把一次图片解读存成文献笔记（B6-7，2026-12-08）。

    ## 为什么 `document_id` 可空

    大多数情况下从 `image_key` 就能推出来（`pdf-images/{document_id}/…`）。
    但实验图表（`experiment-figures/{record_id}/…`）不是按文献分层的，
    那时推不出来 —— 由前端显式传，传不出就明确报错让用户选文献
    （见接口的 `document_id is None` 分支）。

    **不猜**：随便挂到「最近一篇文献」上会让用户在自己的文献里
    读到一张不属于它的图的描述，而他会以为是 AI 认错了。
    """

    image_key: str = Field(..., max_length=512)
    """解读得到的正文（就是 `AskImageResult.answer`）"""
    answer: str = Field(..., min_length=1, max_length=8000)
    question: str | None = Field(default=None, max_length=500)
    document_id: uuid.UUID | None = Field(default=None)


class SaveImageNoteResult(BaseModel):
    note_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    title: str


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


#: `pdf-images/{document_id}/{owner}/{hash}.png` —— 从存储键反推文献 id。
_IMAGE_KEY_RE = re.compile(r"^pdf-images/(?P<doc>[0-9a-f\-]{32,36})/")


def _document_id_from_key(image_key: str) -> uuid.UUID | None:
    """从图片存储键里推文献 id；推不出返回 None。

    ## 为什么用正则而不是 split("/")

    key 里可能出现多余的分隔符或前后空格（前端拼接时）。正则锚定开头，
    形状不对就返回 None，比 split 后取下标安全 —— 后者越界会抛异常，
    而这里「推不出来」是可以预期的正常情况（实验图表就不是这个形状）。
    """
    match = _IMAGE_KEY_RE.match((image_key or "").strip())
    if match is None:
        return None
    try:
        return uuid.UUID(match.group("doc"))
    except ValueError:
        # 32 位无连字符 hex 也能被 UUID 接受；真不合法就当作推不出
        return None


@router.post(
    "/save-note",
    response_model=SaveImageNoteResult,
    status_code=201,
    summary="把图片解读存成文献笔记（B6-7）",
)
def api_save_note(
    payload: SaveImageNoteRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SaveImageNoteResult:
    """把「问 AI」得到的解读写进某篇文献的笔记里。

    ## 为什么要有这个接口（B6-7）

    图片理解在这之前是**能力无出口**：用户问出了有用的解读，
    看完就没了 —— 想留着只能自己复制粘贴到别处，而多数人不复制。
    笔记是项目里已有的沉淀位置（`document_notes`），接上就行。

    ## 笔记标题带「配图解读」前缀

    用户翻笔记列表时，需要一眼分清「我手写的摘录」和「AI 对图的解读」。
    前缀是最省的做法，且不新增字段。
    """
    document_id = payload.document_id
    if document_id is None:
        document_id = _document_id_from_key(payload.image_key)
    if document_id is None:
        raise ApiError(
            422,
            "DOCUMENT_REQUIRED",
            "这张图不在某篇文献的原文里（可能是实验图表），"
            "请指定要存进哪篇文献的笔记",
        )

    # 把问题与回答拼成笔记正文：只存回答的话，日后看不懂当初问的是什么
    body = payload.answer.strip()
    if payload.question and payload.question.strip():
        body = f"问：{payload.question.strip()}\n\n{body}"

    note = notes.create_note(
        db,
        user=user,
        document_id=document_id,
        content=body,
        title=_note_title(payload.answer),
    )
    document = library.get_visible(db, user, document_id)

    record_audit(
        db,
        action=AuditAction.note_create,
        actor=user,
        target_type="document",
        target_id=document_id,
        detail={"source": "vision", "image_key": payload.image_key[:200]},
    )

    return SaveImageNoteResult(
        note_id=note.id,
        document_id=document_id,
        document_title=document.title,
        title=note.title,
    )


def _note_title(answer: str) -> str:
    """笔记标题：取回答第一句，最多 40 字。

    ## 为什么不固定写「配图解读」

    十几条笔记全叫「配图解读」时分不清哪条是哪条。取第一句至少
    能看出「这张图讲的是孔隙形貌」还是「这张图是工艺流程图」。
    前缀仍保留 —— 它回答「这条笔记是怎么来的」。
    """
    first = (answer or "").strip().split("\n")[0]
    # 中文句号/问号/感叹号都算一句结束
    for stop in ("。", "！", "？", ".", "!", "?"):
        index = first.find(stop)
        if index > 0:
            first = first[:index]
            break
    first = first.strip()
    if len(first) > 40:
        first = first[:39] + "…"
    return f"配图解读：{first}" if first else "配图解读"
