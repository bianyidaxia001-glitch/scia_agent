"""检索配置与检索日志模型（FR1.1 / FR1.2）。

设计说明：
- KeywordGroup 描述「检索什么」：关键词 + 同义词组 + 布尔逻辑 + 作者/期刊/年份范围 + 目标源 + 计划频率；
- SearchRun 记录「每次对某个源的一次执行」：查询串、状态、耗时、结果数、字段完整率、实际生效的过滤条件；
  一个关键词组的一次检索会产生多条 SearchRun（每源一条），用 batch_id 归组，便于「每源提供检索日志」；
- SearchHit 记录检索到的候选文献，带可解释的相关性评分与去重标记，可一键导入文献库。
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class ScheduleFrequency(str, Enum):
    """检索计划频率。"""

    manual = "manual"
    daily = "daily"
    weekly = "weekly"


class BooleanLogic(str, Enum):
    """关键词组之间的组合逻辑。"""

    and_ = "AND"
    or_ = "OR"


class SearchRunStatus(str, Enum):
    """单源检索执行状态。"""

    success = "success"
    partial = "partial"
    failed = "failed"


class SearchHitState(str, Enum):
    """候选文献处理状态。"""

    new = "new"
    imported = "imported"
    ignored = "ignored"


class KeywordGroup(Base):
    """关键词组（FR1.1）。

    语义约定（可解释、可预测）：
    - 关键词列表中的每个词各自成为一个「词项组」；
    - synonyms 中的每个列表是**一个**同义词组，组内为 OR 关系；
    - 词项组之间按 boolean_logic 组合（AND：全部命中；OR：命中任一）。
    """

    __tablename__ = "keyword_groups"
    __table_args__ = (Index("uq_keyword_groups_owner_name", "owner_id", "name", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)

    keywords: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    synonyms: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    boolean_logic: Mapped[str] = mapped_column(
        String(8), nullable=False, default=BooleanLogic.and_.value
    )

    authors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    venues: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    year_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    year_to: Mapped[int | None] = mapped_column(Integer, nullable=True)

    sources: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    schedule: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ScheduleFrequency.manual.value
    )
    # 是否共享给全部已审核会员（管理员维护的公共关键词组）
    is_shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<KeywordGroup {self.name!r}>"


class SearchRun(Base):
    """单源检索执行日志（FR1.2 的「检索日志」证据）。"""

    __tablename__ = "search_runs"
    __table_args__ = (
        Index("ix_search_runs_group_source", "group_id", "source"),
        Index("ix_search_runs_batch", "batch_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # 同一次「关键词组检索」产生的多个单源执行共享同一 batch_id
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    group_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("keyword_groups.id"), nullable=False
    )
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)

    source: Mapped[str] = mapped_column(String(32), nullable=False)
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    # 实际生效的过滤条件（哪些被该源支持），保证结果可解释
    applied_filters: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    new_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 字段完整率：{title: 1.0, authors: 0.98, ...}（FR1.2 验收指标）
    field_completeness: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<SearchRun {self.source} {self.status} n={self.result_count}>"


class SearchHit(Base):
    """检索到的候选文献。"""

    __tablename__ = "search_hits"
    __table_args__ = (
        Index("ix_search_hits_run", "run_id"),
        Index("ix_search_hits_group_dedup", "group_id", "dedup_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("search_runs.id"), nullable=False)
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("keyword_groups.id"), nullable=False)

    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    authors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    venue: Mapped[str | None] = mapped_column(String(512), nullable=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    # 可解释的相关性评分：关键词命中覆盖率（标题加权）+ 命中词说明
    relevance_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    score_reason: Mapped[str | None] = mapped_column(String(512), nullable=True)

    dedup_key: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    # 检索时该文献是否已存在于检索发起者的文献库中
    library_duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SearchHitState.new.value, index=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("documents.id"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<SearchHit {self.source} {self.title[:30]!r}>"
