"""文献笔记（B-4）。

## 为什么要落库而不是存在会话里

问答会话是"按提问顺序"组织的，文献笔记是"按文献"组织的。同一个结论在会话里散落在几十条
消息中，回头看时找不到；挂到文献上才能形成"这篇文献我知道什么"的累积。

## 为什么引用要存快照

只存 `chunk_id` / `message_id` 这类外键，一旦文献被重新分块、消息被删除，笔记里的引用就变成
悬空指针。因此在写入时把引用（编号 / 标题 / 片段摘要 / 出处）整体拍一份 JSON 快照，
让笔记在原始数据变动后仍能自证"当时依据的是哪一段"。

## 两种笔记共用一张表（2026-12-02）

这张表有两种来源，靠 `paragraph_index` 是否为空区分，不给 `content` 加语义：

| 来源 | paragraph_index | content 含义 | 典型场景 |
|---|---|---|---|
| 问答沉淀 | `NULL` | 助手回答的正文 | 回答里有一段值得存，带 citations 快照 |
| 阅读摘录 | 有值 | 选中的原文 | 读到一句话记下来，带段落锚点 + 批注 |

**为什么不拆两张表**：两者都是"挂在文献下、只有作者可见、能带引用"，
区别只在于摘录多了个定位锚点。拆表会让「我的痕迹」变成一个需要 UNION 的查询，
而列表页最常做的事就是按时间浏览全部。

**为什么锚点要三个字段**：只存段落序号不够 —— 文献重新解析、PDF 换版、段落合并之后，
序号会整体错位，而且**不报错、只安静指错**。所以再存选中位置前 16 字（`anchor_before`）
与后 16 字（`anchor_after`），序号失效时用它们做模糊重定位。
这是论文草稿场景留下的教训：正文每天在改，只靠序号的锚点会在用户正照着改稿时指错位置。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db.session import Base
from app.models.user import utcnow


class DocumentNote(Base):
    """挂在某篇文献下的一条笔记：问答沉淀，或阅读时摘下来的一段原文。"""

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

    # ---- 阅读摘录的定位锚点（2026-12-02 加）----
    # 全为空表示这是问答沉淀的笔记，不是阅读摘录。
    # 段落序号，与 /translate/segments 返回的 index 一致
    paragraph_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: 页码（1 起），PDF 原文模式下摘录时用（B3-18）。
    #: **与 `paragraph_index` 互斥**：两套定位体系不能混用，混用会静默指错位置
    #: （把页码读成段号 → 跳到一段毫不相干的正文）。理由见迁移 `0032` 的 docstring。
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 选中位置前 16 字；序号失效时用它与 anchor_after 做模糊重定位
    anchor_before: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 选中位置后 16 字
    anchor_after: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 我的批注（对这段摘录的想法）。可为空，空表示只摘不评
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<DocumentNote doc={self.document_id} owner={self.owner_id}>"
