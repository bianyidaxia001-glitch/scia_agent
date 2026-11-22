"""文献模型（FR2.1 / FR2.2）。

设计要点：
- 去重键 dedup_key 为「归一化 DOI」或「归一化标题+年份」，并**按上传者维度**唯一：
  多人文献库中不同用户可各自收藏同一篇文献，且不会因唯一约束泄露他人的私有文献；
- 跨用户的疑似重复通过接口返回 possible_duplicates 提示，由可见范围内的用户手动合并（FR2.2）；
- visibility 定义：private=仅本人，team=所有已审核会员，public=所有人（含访客）。
  团队粒度（课题组/子组）待团队模型落地后细化。
"""

import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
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


class DocumentSource(str, Enum):
    """文献来源类型。"""

    pdf = "pdf"
    bibtex = "bibtex"
    doi = "doi"
    link = "link"
    manual = "manual"


class DocumentVisibility(str, Enum):
    """可见范围。"""

    private = "private"
    team = "team"
    public = "public"


class Document(Base):
    """文献条目。"""

    __tablename__ = "documents"
    __table_args__ = (
        # 同一上传者对同一文献只保留一条（自动去重，FR2.2）
        Index("uq_documents_owner_dedup", "owner_id", "dedup_key", unique=True),
        Index("ix_documents_visibility_starred", "visibility", "is_starred"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    # ---------------- 元数据 ----------------
    title: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    authors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    venue: Mapped[str | None] = mapped_column(String(512), nullable=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)
    # 元数据抽取置信度（0—1）；低于 0.6 时前端提示人工复核
    metadata_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    # ---------------- 原文文件（本地存储或对象存储的相对键） ----------------
    file_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    # ---------------- 整理（FR2.2） ----------------
    dedup_key: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    # 标题归一化键：用于跨来源（有 DOI / 无 DOI）识别疑似重复
    title_key: Mapped[str] = mapped_column(String(512), nullable=False, default="", index=True)
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # 标签的可检索编码（"|tag1|tag2|"），用于跨 SQLite/PostgreSQL 的一致过滤
    tags_text: Mapped[str] = mapped_column(String(1024), nullable=False, default="", index=True)
    is_starred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # ---------------- 归属与可见性（FR2.4） ----------------
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    visibility: Mapped[str] = mapped_column(
        String(16), nullable=False, default=DocumentVisibility.private.value, index=True
    )

    #: 归属的研究方向（2026-11-22 文献库分区）。可空 = 未分类。
    #: 与 tags 的区别：tags 是「讲什么」的内容标签（可多个），project 是「属于哪个课题」的归属（只有一个）。
    #: 数据库层未加外键约束（SQLite 默认不强制，加约束需重建表），删除方向时由 service 层置空。
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("research_projects.id"), nullable=True, index=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Document {self.title[:40]!r} owner={self.owner_id}>"
