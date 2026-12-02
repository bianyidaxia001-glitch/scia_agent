"""文献笔记的请求 / 响应模型（B-4）。

两种笔记共用一套模型：问答沉淀（`paragraph_index` 为空）与阅读摘录（有锚点）。
字段全为可选，让同一组接口能同时服务两种来源，不必调用方判断走哪条路。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class NoteCreate(BaseModel):
    content: str = Field(min_length=1, max_length=20000)
    title: str | None = Field(default=None, max_length=200)
    # 引用快照的条数上限。content 有 20000 字上限而 citations 原先没有，
    # 单条笔记可以写入任意体积的 JSON（实测 2000 条约 400KB 也能落库）。
    # 100 条足以覆盖一次问答的全部引用，同时把请求体规模拉回可控范围。
    citations: list[dict[str, Any]] = Field(default_factory=list, max_length=100)

    # ---- 阅读摘录的锚点（2026-12-02）----
    # 段落序号。给了它就是一条「摘录」，不给就是「笔记」。
    # 上限 1e6：实测最长文献 892 段，留 3 个数量级余量够任何真实文档；
    # 卡上限是为了挡住误传 offset（前端把字符偏移当段落号传过一次）。
    paragraph_index: int | None = Field(default=None, ge=0, le=1_000_000)
    # 前 / 后 16 字。64 字节够 16 个汉字（3 字节/字 = 48）+ 余量
    anchor_before: str | None = Field(default=None, max_length=64)
    anchor_after: str | None = Field(default=None, max_length=64)
    # 批注。允许空串（表示清空批注但保留摘录）
    comment: str | None = Field(default=None, max_length=4000)

    def is_excerpt(self) -> bool:
        """这条是不是阅读摘录（而不是问答沉淀）。

        判据只有一个：有没有段落号。`content` 与 `comment` 都不参与判断 ——
        只摘不评的摘录 comment 为空，但它仍是摘录。
        """
        return self.paragraph_index is not None


class NoteUpdate(BaseModel):
    """修改笔记。目前只开放批注与标题。

    **刻意不允许改 content / paragraph_index**：正文改了，锚点就对不上，
    这条摘录会安静地指向另一段。要改正文请删掉重摘。
    """

    comment: str | None = Field(default=None, max_length=4000)
    title: str | None = Field(default=None, max_length=200)


class NoteFromMessage(BaseModel):
    """把某条问答回答沉淀为笔记。"""

    message_id: uuid.UUID
    document_id: uuid.UUID
    title: str | None = Field(default=None, max_length=200)


class NotePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    title: str | None = None
    content: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    qa_session_id: uuid.UUID | None = None
    qa_message_id: uuid.UUID | None = None
    # 阅读摘录的锚点；三条全空 = 问答沉淀的笔记
    paragraph_index: int | None = None
    anchor_before: str | None = None
    anchor_after: str | None = None
    comment: str | None = None
    created_at: datetime
    updated_at: datetime
