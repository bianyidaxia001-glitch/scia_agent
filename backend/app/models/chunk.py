"""文档分块模型（RAG 知识库与引用溯源的基础，FR2.3 / FR2.5）。

分块是「引用可溯源」的最小单位：每个 chunk 记录其在原文中的字符区间
（char_start/char_end）与序号，因此任何引用都能精确定位回原文位置。
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class DocumentChunk(Base):
    """文档分块。

    text 同时写入 `chunk_text` 与 `text_search`（小写化副本）：
    后者用于跨 SQLite/PostgreSQL 的一致子串检索（避免方言语义差异）。
    """

    __tablename__ = "document_chunks"
    __table_args__ = (
        Index("uq_document_chunks_doc_index", "document_id", "chunk_index", unique=True),
        Index("ix_document_chunks_owner", "owner_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id"), nullable=False, index=True
    )
    # 冗余 owner_id：让分块检索可以直接按可见范围过滤，无需回表 documents
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)

    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    text_search: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)

    source: Mapped[str] = mapped_column(String(16), nullable=False, default="pdf")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<DocumentChunk doc={self.document_id} #{self.chunk_index}>"
