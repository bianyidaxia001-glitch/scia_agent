"""实验记录的附件行（B5-21）。

## 为什么不塞进 `experiment_records` 的 JSON 列

`steps` / `sections` 是「一条记录自己的结构」，跟着记录走、永远整份读写。
附件不一样：它的主体是**磁盘上的字节**，行只是索引。放在 JSON 里会有三个问题：

1. 删单个附件要「读整列 → 过滤 → 写回」，两条并发请求会互相覆盖；
2. 没有 `id` 就没法做「下载这一个附件」的稳定路由（key 是存储层随机串）；
3. 按附件查（「这个人传过哪些 csv」）需要全表扫 JSON。

## 为什么 `record_id` 上建索引

主查询是「这条记录有哪些附件」。没有索引时每打开一条记录都要全表扫一遍附件表 ——
演示库只有几十行看不出来，真实使用几个月就会明显。

## 为什么 `ondelete="CASCADE"`

`experiment_records` 被删时，数据库层直接把附件行一起删掉。
但**磁盘文件不归数据库管**，所以 `experiment.delete_record` 还要调
`experiment_attachment.clear_attachments` 清目录 —— 两件事都不能省。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class ExperimentAttachment(Base):
    """一份挂在实验记录上的文件（原始数据、表格、说明文档、压缩包）。"""

    __tablename__ = "experiment_attachments"
    __table_args__ = (
        # 主查询：某条记录的全部附件，按上传时间正序
        Index("ix_experiment_attachments_record", "record_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    record_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("experiment_records.id", ondelete="CASCADE"),
        nullable=False,
    )

    #: 谁传的。与 `DocumentAttachment.uploaded_by` 同口径：
    #: 记录可能被 admin 读，但附件的上传者要单独记（将来做「谁补的原始数据」）
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False
    )

    #: 存储层相对键（`storage.resolve()` 解析成绝对路径）
    file_key: Mapped[str] = mapped_column(String(512), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)

    #: 展示用类型名（数据表 / 表格 / PDF / 文本 / 压缩包）。
    #: **不参与校验** —— 白名单在 `services/experiment_attachment.ALLOWED_SUFFIXES`
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="文件")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ExperimentAttachment {self.filename!r} record={self.record_id}>"
