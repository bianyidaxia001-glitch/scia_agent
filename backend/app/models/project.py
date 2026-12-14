"""研究项目（文献库的「研究方向」维度）。

## 为什么需要这一层

需求方 2026-11-22 的原话是「不要把所有文献都存在一个数据库中，要根据研究方向
分类起来」。落地方式是**逻辑分区**：文献多一列 `project_id`，界面按方向切换。
不物理分库（每方向一个 sqlite 文件）—— 198 篇 / 7 MB 的场景，分库在使用体验上
完全一样，但备份、迁移、新增方向、跨方向统计四件事全部变复杂。

## 为什么不复用 Document.tags

`tags` 是「这篇讲什么」的内容标签（激光功率、孔隙率、ESG……），一篇文献可以有十几个；
`project` 是「这篇属于哪个课题」的归属，一篇文献只属于一个方向。两者的基数、
维护方式、界面位置都不同，混在一个 JSON 数组里会让「切方向」变成数组包含查询，
既慢又容易写错。所以是独立的一列外键，与 tags 并存。

## 删除方向不删文献

`documents.project_id` 可空，删方向后文献退回「未分类」。
SQLite 默认不强制外键（`PRAGMA foreign_keys=OFF`），所以**置空逻辑写在 service 层**
（`project_service.delete_project`），而不是依赖数据库的 `ON DELETE SET NULL`——
写在应用层才能被测试守住，也不会因为换库而行为变化。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow

#: 学科分流。与 Document 的学科标签保持一致，用于「新建方向时的默认分组」
SUBJECT_MATERIAL = "material"
SUBJECT_FINANCE = "finance"
SUBJECT_OTHER = "other"


class ResearchProject(Base):
    """一个研究方向（= 一组文献的归属）。"""

    __tablename__ = "research_projects"
    __table_args__ = (
        # 同一人不能有两个同名的方向：否则切换条上会出现两个一样的项，没法选
        Index("uq_research_projects_owner_name", "owner_id", "name", unique=True),
        Index("ix_research_projects_owner_archived", "owner_id", "is_archived"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )

    #: 方向名，如「激光增材制造缺陷控制」。界面上就是切换条的文案
    name: Mapped[str] = mapped_column(String(128), nullable=False)

    #: 学科分流：material / finance / other
    subject: Mapped[str] = mapped_column(String(32), nullable=False, default=SUBJECT_OTHER)

    #: 一句话说明，界面上显示在方向名下方（可空）
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: 标识色（#rrggbb），前端用来给切换条上的圆点着色；不做调色板约束
    color: Mapped[str] = mapped_column(String(16), nullable=False, default="#2563eb")

    #: 归档：不删除、但默认不在切换条里出现（历史方向会越攒越多）
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ResearchProject {self.name!r} subject={self.subject}>"
