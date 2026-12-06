"""章节版本历史（B4-8）。

## 为什么另开一张表，而不是复用 `paper_sections.revision`

`revision` 是**乐观锁**：它的唯一职责是「我手上这份是不是最新的」，所以它只能
单调加一、只保留当前值。把它当历史用会立刻撞上三件事：

1. **它答不出「上一版是什么」** —— 只有数字变了，正文早被覆盖；
2. **它会被不该算作「作者改稿」的动作推进** —— 引用重排（`renumber`）也 ++，
   而那不是作者做的编辑，不该出现在「我改了什么」的时间轴上；
3. **并发校验要求它只增不改** —— 而回滚必须是「内容往回退、版本号往前走」，
   两者混在一个字段里，回滚就会破坏并发校验。

所以这里存的是**内容快照**，`revision` 只作为「这一版对应当时的服务端版本号」
留在旁边做对照，不参与任何校验。

## 为什么存「覆盖前」的内容

用户要的是「刚才那版更好，退回去」。所以每次即将覆盖时，先把**当前（覆盖前）**
的内容存一条 —— 这条就代表「刚才那版」。若反过来存「覆盖后」，用户点回滚
会回到刚刚保存的那一版，看起来像「回滚没生效」（`review_versions` 踩过同一个坑）。

## 为什么带 `title`

章节标题可以改（`save_section` 支持传 title），而它不在 `content` 里。
不带 title 的话，回滚只能回正文，标题停在被改后的样子 —— 一半对一半错，
用户很难描述自己遇到了什么。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class PaperSectionVersion(Base):
    """一章正文的一个历史快照。"""

    __tablename__ = "paper_section_versions"
    __table_args__ = (
        # 列表按「新→旧」翻，索引方向与查询方向一致
        Index("ix_paper_section_versions_section_created", "section_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    section_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("paper_sections.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    #: 快照时的章节标题。回滚要连标题一起回去 —— 它不在 content 里
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")

    #: 这一版对应当时的 `paper_sections.revision`。**只作对照，不参与校验**
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    #: 为什么会拍这一版：save / generate / renumber / restore
    #:
    #: 用字符串而不是 Enum：将来加一类原因（比如「导入覆盖」）不需要迁移。
    #: 前端按标签表映射，未知值原样显示 —— 显示成 `import` 也比如白或报错好。
    reason: Mapped[str] = mapped_column(String(16), nullable=False, default="save")

    #: 谁改的。可空：历史数据、以及将来可能有的系统动作
    editor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<PaperSectionVersion section={self.section_id} rev={self.revision} {self.reason}>"
