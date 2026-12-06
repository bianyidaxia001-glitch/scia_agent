"""抽取表单元格的人工修改记录（B4-2）。

## 为什么需要它

抽取表是主视图，用户一定会改：模型抽的句子太长、维度填错、或者干脆是错的。
如果改完只落在 `reviews.content` 里，「有修改记录」就只是一句空话 ——
说不出改了哪几格、原本是什么、谁改的。

## 与 `reviews.content` 的分工

| 位置 | 存什么 |
|---|---|
| `reviews.content.extraction_table` | **当前**状态（含人工修改后的文本） |
| 本表 | **过程**（每一笔改动的前后值） |

重新生成会整块覆盖 `content`，但本表保留 —— 这是「上一版人工改过哪里」
唯一的痕迹。所以这里同时快照 `document_title`：文献被删也还能读懂记录。

## `new_status` 为什么单独存

`old_status → new_status` 本身就是信息：
`not_reported → edited` 是「补上了原文没写的」，
`ok → cleared` 是「人工判定这一格不该有内容」。
只存文本看不出这两种操作的区别。
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class ReviewExtractionEdit(Base):
    """一笔单元格修改。只增不改 —— 回滚也记成新的一笔。"""

    __tablename__ = "review_extraction_edits"
    __table_args__ = (
        Index("ix_review_extraction_edits_review_created", "review_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    review_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("reviews.id"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    # 快照：文献被删后，记录仍能读懂「当时改的是哪篇」
    document_title: Mapped[str] = mapped_column(String(512), nullable=False)
    dimension: Mapped[str] = mapped_column(String(64), nullable=False)
    # 允许空串：清空一格是合法操作，空串本身就是「改成空」
    old_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    new_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    old_status: Mapped[str] = mapped_column(String(20), nullable=False)
    new_status: Mapped[str] = mapped_column(String(20), nullable=False)
    editor_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ReviewExtractionEdit {self.dimension} {self.old_status}->{self.new_status}>"
