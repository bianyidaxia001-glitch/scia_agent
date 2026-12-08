"""文献附件（B3-5，2026-12-04）。

## 为什么要独立一张表

`documents` 上原本只有一组扁平的文件列（`file_key` / `file_name` / `file_size`），
含义是「这篇文献的原文 PDF」，**一篇只能有一个文件**。真实场景里一篇文献会挂：

- 原文 PDF（`fulltext`）
- 补充材料 / 附录（`supplement`）
- 数据集 / 表格（`dataset`）
- 审稿意见 / 录用函（`letter`）
- 阅读笔记导出（`note`）

一个文件列装不下，也没有地方记「这是什么东西」。

## 为什么保留 `documents.file_key`

D7 的兼容决定：`file_key` 是**原文 PDF 的旧指针**，被阅读器、PDF 导图、
分块、去重扫描等 6 处直接读。迁移（0028）会把它同步成一行 `kind=fulltext`，
但**字段本身保留一版**：

- 若改成「只读附件表」，上面 6 处要同时改，任何一处漏改就是「原文打不开」，
  而这在测试里只表现为某个功能的 404 —— 定位成本远高于收益；
- 双写期间**以 `file_key` 为准**（`library.fulltext_file_key` 优先读它），
  附件表只作为「可列出的清单」。等 B3-13（pdf.js 阅读器重做）落地时再翻转。

## `kind` 为什么用字符串不用枚举

与 `jobs.status` 同样的取舍：SQLite 不支持枚举，PG 加值受限。
但这里更重要的理由是**允许扩展**：用户想挂「代码」「图片」，不该因为
枚举里没有就得改迁移。约定只在前端做展示映射，后端不校验白名单
（校验会让「先上传再分类」这种用法直接失败）。
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class AttachmentKind:
    """常用附件类型（只是约定，不是白名单）。

    放在同一个模块里而不是 `enum`：见模块 docstring —— 后端不校验，
    给了枚举会让调用方误以为「不在列表里就是非法」。
    """

    #: 原文 PDF（有文字层，可参与全文检索）
    fulltext = "fulltext"
    #: 原文是**扫描版**（无文字层，B3-29）。
    #:
    #: 与 `fulltext` 分开而不是共用：`fulltext` 的语义是「这篇能检索全文」，
    #: 阅读器、分块、PDF 导图都按它找文件。扫描版只 downloaded 得到、
    #: 检索不到 —— 混进 `fulltext` 会让「有原文就该能搜」这个前提失效。
    fulltext_scan = "fulltext_scan"
    supplement = "supplement"
    dataset = "dataset"
    letter = "letter"
    note = "note"
    other = "other"


class DocumentAttachment(Base):
    """一份挂在文献上的文件。"""

    __tablename__ = "document_attachments"
    __table_args__ = (
        # 主查询：某篇文献的全部附件，按上传时间正序
        Index("ix_document_attachments_doc", "document_id", "created_at"),
        # 「这篇有没有原文」——全文检索/阅读器的前置判断会走它
        Index("ix_document_attachments_doc_kind", "document_id", "kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id"), nullable=False
    )

    #: 种类：fulltext / supplement / dataset / letter / note / other（见 AttachmentKind）
    kind: Mapped[str] = mapped_column(
        String(24), nullable=False, default=AttachmentKind.other
    )

    #: 存储层相对键（`storage.resolve()` 解析成绝对路径）
    file_key: Mapped[str] = mapped_column(String(512), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)

    #: 谁传的。附件可能由管理员补挂到别人的文献上，所以要单独记
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<DocumentAttachment {self.kind} {self.filename!r} doc={self.document_id}>"
