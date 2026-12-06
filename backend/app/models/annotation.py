"""文献标注（B3-14）。

## 与「笔记」的分工

`document_notes`（B-4）是**摘录**：一段原文 + 我的想法，按时间流浏览。
标注是**画在纸上的东西**：高亮、下划线、删除线、区域框、便签，必须能回到原文位置。

两者不合并：摘录可以是「我觉得这段重要」的整段文字，标注要回答「在哪一页的哪个矩形」。
把矩形塞进笔记表会让「我的痕迹」每次列出来都要解析一堆几何数据。

## 坐标为什么存归一化值

计划表点名的坑：**存像素，换屏就错位**。

PDF 页在屏幕上没有固定像素尺寸 —— 缩放档位 8 个、还有「适应宽度」这种算出 1.13 的情况、
Retina 上 DPR 是 2。任何一处存成 px，换个窗口宽度重新打开就会偏到别处，
而且**不报错**：标注还在，只是画在了隔壁那行字上。

所以 `rects` 里每个矩形都是**相对页面宽高的小数**（0~1，5 位小数）：

```
{"x": 0.214, "y": 0.337, "w": 0.412, "h": 0.021}
```

渲染时乘当前页的显示宽高。这样同一份标注在 50% 与 300% 缩放下落点一致。

## 为什么一条标注有多个矩形

PDF 的文字层是按「行」拆 span 的。选中三行文字会得到 3 个矩形；
强行合并成一个大矩形会把行间空白也涂上，看着像涂错。所以 `rects` 是列表。

## 颜色为什么存名字不存 hex

`yellow` / `green` / `blue` / `pink` / `gray`。存 hex 的话，哪天要调整那 5 个颜色的
具体色值（比如深色模式下要换一套），历史标注会全部停在旧色上 —— 而标注是长期数据，
不像界面元素那样能整体重刷。色值由前端 token 决定。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db.session import Base
from app.models.user import utcnow


class AnnotationKind(StrEnum):
    """五种标注形态（计划表 B3-14 的判据）。"""

    highlight = "highlight"
    underline = "underline"
    strikeout = "strikeout"
    #: 区域框选：面积大、通常框图表；文本可以为空
    area = "area"
    #: 便签：贴一行小字，点开看备注
    note = "note"


class AnnotationColor(StrEnum):
    """五种颜色。**存名字不存 hex**，理由见模块 docstring。"""

    yellow = "yellow"
    green = "green"
    blue = "blue"
    pink = "pink"
    gray = "gray"


class DocumentAnnotation(Base):
    """一条标注。属于**某个人**，不随文献共享。"""

    __tablename__ = "document_annotations"
    __table_args__ = (
        # 主查询：某篇文献下我的标注，按页排
        Index("ix_document_annotations_doc_owner", "document_id", "owner_id", "page"),
        # 「我的全部标注」跨文献浏览时用
        Index("ix_document_annotations_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: 标注是**个人批注**：只有作者本人能看能改。别人的高亮不该出现在我的页面上。
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    #: 页码，1 起。0 及以下在 schema 层就挡掉
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    color: Mapped[str] = mapped_column(String(16), nullable=False)

    #: 归一化矩形列表 `[{x,y,w,h}]`，全部是 0~1 的小数。见模块 docstring
    rects: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)

    #: 选中的原文。区域框选时为空（框的是图，没有文字）
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: 备注。`note` 类型必填（由 schema 挡），其余可选
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<DocumentAnnotation doc={self.document_id} p{self.page} {self.kind}>"
