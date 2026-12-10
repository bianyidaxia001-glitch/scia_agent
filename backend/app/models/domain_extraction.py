"""LLM 抽取结果缓存表（B9-6）。

## 为什么这个模型单独放在 `app/models/` 而不是留在 service 里

原先定义在 `app/services/domain/extraction_cache.py:53`。功能上完全正常：
业务代码 import 它、表建得出来、查询也没问题 —— **但 Alembic 看不见它**。

`alembic/env.py` 只 `import app.models`，`target_metadata = Base.metadata`。
模型没被 `app.models` 转出 → 元数据里没有这张表 → 库里有、模型里"没有"。
后果不是报错，是下一支 `alembic revision --autogenerate` 会**自动生成
`op.drop_table('domain_extractions')`**。

而这张表恰恰是 B9-6 存在的理由：LLM 抽取在关系层面**不可复现**
（实测同一段摘要跑三次得到 4 / 4 / 7 条关系），所以结果必须缓存下来复用。
删掉 = 不可重建（得重新花钱抽，且抽出来的关系条数还不一样）。

**「模型必须放在 app/models/ 且被 __init__ 转出」是这个仓库的硬约定**，
这条注释就是给下一个把 ORM 类写在 service 里的人看的。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DomainExtraction(Base):
    """一次 LLM 抽取的结果快照。见模块 docstring。"""

    __tablename__ = "domain_extractions"
    __table_args__ = (
        Index(
            "uq_domain_extractions_doc_ontology",
            "document_id",
            "ontology_id",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: 本体 id（`generic` / `additive` / `corporate_finance` …）
    ontology_id: Mapped[str] = mapped_column(String(32), nullable=False)
    #: 抽取时的版本。与当前版本不同则重抽。
    version: Mapped[str] = mapped_column(String(32), nullable=False)

    #: `[{name, type, quote}]`
    entities: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: `[{subject, predicate, object, quote, confidence}]`
    relations: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: 被丢弃条目的统计（按原因），排查「为什么这篇抽得少」用
    dropped: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    entity_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    relation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
