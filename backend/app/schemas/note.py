"""文献笔记的请求 / 响应模型（B-4）。"""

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
    created_at: datetime
    updated_at: datetime
