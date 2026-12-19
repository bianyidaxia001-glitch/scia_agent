"""文献集合（M1-1，2026-12-19）：Zotero 式「集合树」。

## 为什么另起一张表，而不是复用「研究方向」ResearchProject

| | 研究方向 `research_projects` | 集合 `collections` |
|---|---|---|
| 归属 | 一篇文献**只属于一个**方向（`documents.project_id` 单值外键） | 一篇文献**可以进多个**集合（多对多） |
| 结构 | 平铺一层 | **可嵌套**（parent_id 自引用，树） |
| 用途 | 分区（按课题切库） | 组织（拖拽归类，像 Zotero 的 Collection） |

两者**并存活**：方向继续做「切到某个课题」的筛选条，集合做「我按自己的习惯建目录」。
不互相替代 —— 把方向改成集合会破坏演示数据里 6 个方向的分区，把集合并进方向又做不出嵌套。

## 删除不删文献

删集合 = 删集合行 + `collection_documents` 关联行 + **子集合一起删**（树口径）；
`documents` 一行不动。级联在 service 层显式做（同 `project_service.delete_project` 的理由：
SQLite 不强制外键，写在应用层才能被测试守住）。

## 同名校验在 service 层

`(owner_id, parent_id, name)` 的唯一性靠 service 查重（409 `COLLECTION_NAME_TAKEN`）。
不建数据库唯一索引：SQLite 里 `NULL` 互不相等 —— 根集合（`parent_id IS NULL`）的
重名拦不住，建了也白建，不如统一在应用层判。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class Collection(Base):
    """一个文献集合（树节点）。**仅本人可见**（个人组织习惯，同矩阵 / 答辩口径）。"""

    __tablename__ = "collections"
    __table_args__ = (
        # 主查询：某人的整棵树（按 parent + sort_order 排）
        Index("ix_collections_owner_parent", "owner_id", "parent_id", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    #: 父集合；`None` = 根（顶层）。删父集合时子集合一起删（service 层做）。
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("collections.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    #: 同级排序（小的在前）。新建时取同级最大值 + 1；不传则 0 也能用（并列按 created_at）。
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class CollectionDocument(Base):
    """集合 ↔ 文献 的关联行（多对多）。"""

    __tablename__ = "collection_documents"
    __table_args__ = (
        # 同一集合里同一篇只能出现一次（加入幂等）
        Index("uq_collection_documents", "collection_id", "document_id", unique=True),
        # 反查：这篇文献在哪些集合里（列表页显示「属于哪些集合」用）
        Index("ix_collection_documents_document", "document_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    collection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("collections.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
