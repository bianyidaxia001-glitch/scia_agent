"""AI 文献综述模型（FR2.5）。

综述内容以结构化 JSON 保存（章节 / 对比表 / 时间线 / 研究空白 / 引用列表），
并单独记录**引用校验结果**（可溯源率）——这是「引用可溯源」硬约束的落账位置：

- `citation_total`：生成内容中出现的引用数；
- `citation_traceable`：能对应到真实分块、且引用片段与所述内容有词面支撑的引用数；
- `traceable_rate` = traceable / total。

可溯源率低于阈值时不影响保存，但会在响应与前端明确标注，供人工复核。
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    JSON,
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


class ReviewStatus(str, Enum):
    """综述生成状态。"""

    generating = "generating"
    completed = "completed"
    failed = "failed"


class Review(Base):
    """文献综述。"""

    __tablename__ = "reviews"
    __table_args__ = (Index("ix_reviews_owner_status", "owner_id", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    topic: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ReviewStatus.generating.value, index=True
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )

    #: 所属研究方向（可空 = 未分类）。B2-9（2026-12-04）
    #:
    #: 与 `Document.project_id` 同一口径：**数据库层不建约束**（SQLite 加约束
    #: 需重建表，且默认不强制），删方向时由 `project_service.delete_project`
    #: 在应用层置空 —— 写在应用层才能被测试守住，换库行为也一致。
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("research_projects.id"), nullable=True
    )

    # 选定的文献集与数据规模（可复现：同一 doc_ids + 同一 prompt_version 应产出可比结果）
    doc_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    document_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # 结构化产出：sections / comparison_table / timeline / research_gaps / citations
    content: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    citation_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    citation_traceable: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    traceable_rate: Mapped[float | None] = mapped_column(Float, nullable=True)

    generation_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Review {self.title[:30]!r} {self.status}>"
