"""文献笔记（B-4）。

## 为什么要落库而不是存在会话里

问答会话是"按提问顺序"组织的，文献笔记是"按文献"组织的。同一个结论在会话里散落在几十条
消息中，回头看时找不到；挂到文献上才能形成"这篇文献我知道什么"的累积。

## 为什么引用要存快照

只存 `chunk_id` / `message_id` 这类外键，一旦文献被重新分块、消息被删除，笔记里的引用就变成
悬空指针。因此在写入时把引用（编号 / 标题 / 片段摘要 / 出处）整体拍一份 JSON 快照，
让笔记在原始数据变动后仍能自证"当时依据的是哪一段"。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db.session import Base
from app.models.user import utcnow


class DocumentNote(Base):
    """挂在某篇文献下的一条笔记，可由一次问答回答沉淀而来。"""

    __tablename__ = "document_notes"
    __table_args__ = (
        # 主查询是「某篇文献下我的笔记」，按 (document, owner) 建复合索引
        Index("ix_document_notes_document_owner", "document_id", "owner_id"),
        Index("ix_document_notes_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 来源会话与消息可空：允许手工新建笔记，不强绑一次问答
    qa_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("qa_sessions.id", ondelete="SET NULL"), nullable=True
    )
    qa_message_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("qa_messages.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 引用快照：写入时拍平存下来，避免原始分块/消息变动后引用失效
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<DocumentNote doc={self.document_id} owner={self.owner_id}>"
