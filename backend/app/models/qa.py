"""知识库问答助手的数据模型（RAG QA）。

- `QASession`：一次问答会话，标题由 AI 依据对话主题自动生成（`title_source` 如实标注来源）；
- `QAMessage`：会话内的一条消息（user / assistant），助手消息保存**引用溯源**与检索元信息，
  便于「回答里的每个论断都能点回原文片段」以及事后核对检索参数；
- `QAAttachment` / `QAAttachmentChunk`：会话内上传的附件及其分块，使问答可以**基于上传文件作答**。
"""

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy import Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class QASession(Base):
    """问答会话。"""

    __tablename__ = "qa_sessions"
    __table_args__ = (Index("ix_qa_sessions_owner_created", "owner_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="新会话")
    # 标题来源：pending（待生成）/ llm（由大模型依据对话主题生成）/ fallback（取首问截断）
    title_source: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    # 知识范围：{"doc_ids": [...], "tag": "…", "year": 2024}，空对象表示整个可见文献库
    scope: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<QASession {self.title} messages={self.message_count}>"


class QAMessage(Base):
    """会话消息（用户提问 / 助手回答）。"""

    __tablename__ = "qa_messages"
    __table_args__ = (Index("ix_qa_messages_session_created", "session_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("qa_sessions.id"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)

    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 引用溯源：仅保留在检索片段注册表中真实存在的编号（可点回原文片段）
    citations: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # 检索与生成元信息：命中数、top_k、范围、模型、提示词版本、耗时
    retrieval: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<QAMessage {self.role} chars={len(self.content or '')}>"


class QAAttachment(Base):
    """会话内上传的附件（问答时可基于其内容作答）。

    附件**不属于文献库**：它只服务于所在会话，不参与文献库检索、去重与图谱；
    文本抽取后按与文献一致的分块策略切分并保留字符区间，因此引用同样可回溯到原文位置。
    """

    __tablename__ = "qa_attachments"
    __table_args__ = (Index("ix_qa_attachments_session_created", "session_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("qa_sessions.id"), nullable=False, index=True
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )

    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_key: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    text_source: Mapped[str] = mapped_column(String(16), nullable=False, default="text")
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # ready（已可检索）/ failed（抽取或分块失败，error 说明原因）
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ready")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<QAAttachment {self.file_name} chunks={self.chunk_count}>"


class QAAttachmentChunk(Base):
    """附件分块（与文献分块同口径：保留 char_start/char_end 以便引用回溯）。"""

    __tablename__ = "qa_attachment_chunks"
    __table_args__ = (
        Index("uq_qa_attachment_chunks_index", "attachment_id", "chunk_index", unique=True),
        Index("ix_qa_attachment_chunks_session", "session_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    attachment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("qa_attachments.id"), nullable=False, index=True
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("qa_sessions.id"), nullable=False, index=True
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )

    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    text_search: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<QAAttachmentChunk att={self.attachment_id} #{self.chunk_index}>"

