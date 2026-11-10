"""示例笔记（G08 样板页）—— 给组员的参照物，不是业务功能。

## 这块代码的用途

组员写新菜单时，把这份文件连同另外 6 个文件一起丢给 AI，说「照这个结构写」，
比让它从零发挥要可靠得多。结构对了，合并时才不会到处是分歧。

## 这个实体为什么这么简单

样板页的目的是让人看懂**分层**，不是教业务。所以只保留一个标题 + 一段正文，
把真正难的地方（多表关联、文件上传、外部 API）全部剔除。
看懂了这 7 个文件怎么串起来，再往里加业务就不会跑偏。

## 三个必须照抄的点

1. **`owner_id` 一定要有**：项目里每张业务表都按用户隔离数据。
   少这个字段，A 能看见 B 的数据，这是最容易被忽略也最难补的坑。
2. **索引按查询建，不是按字段建**：主查询是「我的笔记按时间倒序」，
   所以建 `(owner_id, created_at)` 复合索引，而不是给每个字段都加 `index=True`。
3. **`ondelete="CASCADE"`**：用户被删除时，他的笔记跟着删。
   不加这句，删用户会因外键约束失败。

## 交付前可整体删除

这个样板页不进 11 个业务菜单，路由是独立的 `/demo-sample`。
组员都上手之后，连同 `0016` 迁移一起删掉即可，不影响任何现有功能。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class DemoSample(Base):
    """一条示例笔记。"""

    __tablename__ = "demo_samples"
    __table_args__ = (
        # 主查询：「我的笔记，按创建时间倒序」→ 复合索引才用得上
        Index("ix_demo_samples_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # 数据隔离的关键：所有查询都要带 owner_id == 当前用户
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<DemoSample {self.title!r} owner={self.owner_id}>"
