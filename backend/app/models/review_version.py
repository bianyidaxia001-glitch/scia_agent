"""综述的整篇版本快照（B4-7）。

## 为什么需要它

B4-5 让「一节」可以改，但改坏了没有退路：`reviews.content` 是**唯一**的存储，
保存就是把旧值覆盖掉。学生把五节重写成一篇读不通的东西之后，只能重新生成
—— 而重新生成会换掉引用、换掉抽取表，等于把之前的人工成果一起丢掉。

所以整篇保存前先留一份快照。快照是**整篇 JSON**（不做行级 diff）：
`reviews.content` 本来就是整篇结构，拆成行级历史要维护一套 diff 与重放逻辑，
而真正需要的只是「回到上一次的样子」。

## 为什么也存 `title`

标题在一次整篇保存里可改（B4-7 的可编辑面包含它），而它在 `reviews.title`
列里、不在 `content` 里。只快照 content 的话，回滚会把正文还原、标题留在
改过之后的版本 —— 一次「回滚」变成只回滚了一半。

## 为什么只保留最近若干版

每次整篇保存都建一版。用户改一千字可能保存七八次，无上限会让这张表
按人 × 次数增长，而**没人会翻到第 40 版**。`review_document.MAX_VERSIONS`
控制保留数量，写入后按时间剪枝（见 `prune_versions`）。

## 节级保存为什么不建快照

`PUT /{id}/sections/{idx}` 是逐节微调（Ctrl+Enter 一次一节），频率高、改动小，
每一笔都建快照会把这些高频小改动灌满历史，反而把「整篇重写前的那一版」挤掉。
节级改动本身有 `revision` 与 `edited_at` 可追，且整篇保存时会把当前状态一起快照。
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class ReviewVersion(Base):
    """一次整篇保存（或回滚）之前的完整状态。只增不改。"""

    __tablename__ = "review_versions"
    __table_args__ = (
        Index("ix_review_versions_review_created", "review_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    review_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("reviews.id"), nullable=False
    )
    #: 快照时的标题（`reviews.title`）。回滚要连标题一起还原，理由见模块 docstring
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    #: 整篇 `reviews.content` 的副本
    content: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    #: `manual_save`（整篇保存前）/ `restore`（回滚前，保留「回滚前是什么」）
    reason: Mapped[str] = mapped_column(String(64), nullable=False, default="manual_save")
    editor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ReviewVersion {self.review_id} {self.reason} {self.created_at:%Y-%m-%d %H:%M}>"
