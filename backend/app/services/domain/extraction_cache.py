"""LLM 抽取结果缓存（B9-6）—— 实现「不重抽」。

## 为什么需要缓存，而不是只打一个「已抽过」的标记

`build_graph` 是**整体重建**：一进来就删掉所有未锁定的实体与关系。
如果只标记「这篇抽过了」然后跳过去调模型，那重建时这篇文献就一个节点都没有，
图上直接消失。

所以「不重抽」的完整含义是：**重建时用上次存下的结果，不再调模型**。
这就必须把结果（实体 + 关系 + 依据句）持久化。

## 这一层解决的具体问题

LLM 抽取在关系层面**不可复现**。2026-12-09 实测同一段医学摘要连跑 3 次：
实体三次完全一致（7 个），关系 **4 / 4 / 7** 条。`temperature=0.0` 已设，
但 DeepSeek 这类 MoE 模型在温度 0 下仍有专家路由与批处理顺序的非确定性。

图谱要当证据用，所以「同一文献同一版本必须给出同一个图」。
唯一能保证这件事的办法就是**不重新问模型**。

## 版本怎么算

`ontology_id` + `version` 一起决定缓存是否可复用：

- `additive` / `corporate_finance` 这类词典本体 → 用 `EXTRACTOR_VERSION`
  （词典或规则变了才重抽）；
- `generic` 这类 LLM 本体 → 用提示词 front-matter 的 `version`
  **再加**抽取器常量（提示词变了、或清洗规则变了，都要重抽）。

两者分开记账的理由：只改了 LLM 提示词时，词典文献不该被一起作废重抽。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.session import Base

logger = logging.getLogger(__name__)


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


@dataclass
class CachedPayload:
    """从缓存读出来的一份结果（已是最终形态，不需要再校验）。"""

    entities: list[dict[str, Any]]
    relations: list[dict[str, Any]]
    version: str
    from_cache: bool = True

    @property
    def entity_count(self) -> int:
        return len(self.entities)

    @property
    def relation_count(self) -> int:
        return len(self.relations)


def get_cached(
    db: Session, *, document_id: uuid.UUID, ontology_id: str, version: str
) -> CachedPayload | None:
    """取缓存。版本不匹配返回 None（调用方应重抽并覆盖）。

    **版本不匹配时不删旧行** —— 重抽失败的话旧缓存还在，下次仍可用。
    删除发生在 `save()` 成功之后。
    

    **读**：缓存命中即用，写路径是 `store`。
    """
    row = db.scalars(
        select(DomainExtraction).where(
            DomainExtraction.document_id == document_id,
            DomainExtraction.ontology_id == ontology_id,
        )
    ).first()
    if row is None:
        return None
    if row.version != version:
        logger.info(
            "抽取缓存版本不符，将重抽 doc=%s ontology=%s 缓存版本=%s 当前=%s",
            document_id, ontology_id, row.version, version,
        )
        return None
    return CachedPayload(
        entities=list(row.entities or []),
        relations=list(row.relations or []),
        version=row.version,
    )


def save(
    db: Session,
    *,
    document_id: uuid.UUID,
    ontology_id: str,
    version: str,
    entities: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    dropped: dict[str, int] | None = None,
) -> DomainExtraction:
    """写入（或覆盖）缓存。同一 (文献, 本体) 只留一行。"""
    row = db.scalars(
        select(DomainExtraction).where(
            DomainExtraction.document_id == document_id,
            DomainExtraction.ontology_id == ontology_id,
        )
    ).first()
    if row is None:
        row = DomainExtraction(
            document_id=document_id, ontology_id=ontology_id, version=version
        )
        db.add(row)
    row.version = version
    row.entities = entities
    row.relations = relations
    row.dropped = dropped or {}
    row.entity_count = len(entities)
    row.relation_count = len(relations)
    db.flush()
    return row


def purge(db: Session, *, document_id: uuid.UUID | None = None) -> int:
    """清缓存。换模型或想强制重抽时用。

    `document_id` 为 None 时清全部 —— 那是「整个库重新抽一遍」的动作，
    调用方应当先确认，不要顺手调。
    """
    q = db.query(DomainExtraction)
    if document_id is not None:
        q = q.filter(DomainExtraction.document_id == document_id)
    n = q.delete(synchronize_session=False)
    db.flush()
    return n


def cache_stats(db: Session) -> dict[str, Any]:
    """缓存概况，给前端「哪些文献抽过、用的哪版」用。"""
    rows = list(db.scalars(select(DomainExtraction)).all())
    by_ontology: dict[str, int] = {}
    for row in rows:
        by_ontology[row.ontology_id] = by_ontology.get(row.ontology_id, 0) + 1
    return {
        "documents_cached": len({row.document_id for row in rows}),
        "rows": len(rows),
        "by_ontology": by_ontology,
        "total_entities": sum(row.entity_count for row in rows),
        "total_relations": sum(row.relation_count for row in rows),
    }
