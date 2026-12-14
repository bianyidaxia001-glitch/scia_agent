"""选题方案与成果模型（菜单 #1「科研选题」、#11「成果展示与 PPT」）。

## 选题方案的三维度为什么单独标记来源

需求方要的三个维度是「国家政策 / 市场背景 / 社会痛点」。这三项**没有真实数据源**：
- 政策要爬政府网站，格式混乱且更新频繁；
- 市场数据要买行业报告（付费）；
- 社会痛点更没法定量获取。

5 天工期内唯一诚实的做法是：让大模型根据研究方向推演，然后在页面上明确标注「模型推演，需人工核实」。
为了这个标注能落到数据层而不只是页面文案，每条维度的依据都带 `source` 字段：
- `literature`：来自文献，可溯源（带 document_id），可信
- `model_inferred`：模型推演，需人工核实

页面据此逐条打标，而不是整页笼统说一句「仅供参考」。被答辩追问「哪一条是推的」时能精确指出来。

## 成果表为什么不直接查论文和实验

成果看板要一页汇总「论文 / 研究点 / 实验 / 图表」四类。前三类分散在三张表，第四类只是文件引用。
如果看板每次现查现拼，一是慢，二是「哪些成果想拿出来展示」这件事本身需要人工筛选
（不是所有实验都值得放进组会 PPT）。
因此 `achievement` 是一张**策展表**：用户手动把某项产出提名为一条成果，附带展示用的措辞和排序。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db.session import Base
from app.models.user import utcnow


class TopicPlanStatus(str, Enum):
    """选题方案状态。"""

    generated = "generated"  # 刚生成，未处理
    exploring = "exploring"  # 用户在考察
    chosen = "chosen"  # 选定，作为后续实验/论文的起点
    discarded = "discarded"  # 放弃


class EvidenceSource(str, Enum):
    """证据来源。决定页面上打什么标。"""

    literature = "literature"  # 来自文献，可溯源
    model_inferred = "model_inferred"  # 模型推演，需人工核实


class TopicPlan(Base):
    """一个选题方案。

    一次生成产生 3 个方案，是 3 条独立记录而不是一条记录里装 3 个对象：
    用户会对单个方案做「选定 / 放弃」，也会单独拿一个方案去开实验，拆开才好挂外键。
    """

    __tablename__ = "topic_plans"
    __table_args__ = (
        # 主查询是「某次生成的全部方案，按批次看」
        Index("ix_topic_plans_owner_batch", "owner_id", "batch_id"),
        Index("ix_topic_plans_owner_status", "owner_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # 同一次生成共享一个 batch_id，便于「换一批方案」
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    # 同一批次内的序号 1/2/3，决定页面展示顺序
    seq: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    # 用户输入的研究方向，留痕以便重跑
    research_direction: Mapped[str] = mapped_column(String(500), nullable=False)

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # 三维度：{"policy": {...}, "market": {...}, "pain_point": {...}}
    # 每个子对象形如：
    #   {"text": "...", "source": "model_inferred", "document_id": null, "chunk_ids": []}
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    # 支撑文献：[{"document_id": "...", "title": "...", "chunk_id": "...", "snippet": "..."}]
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)

    # 创新点 / 可行性 / 风险，自由结构
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    # 是否存在模型推演的维度。冗余成布尔，便于「一键筛出所有需要人工核实的方案」
    needs_verification: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=TopicPlanStatus.generated.value, index=True
    )

    # 生成留痕：{"model": "...", "prompt_hint": "...", "generated_at": "..."}
    generation_meta: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<TopicPlan {self.title!r} seq={self.seq} status={self.status}>"


class AchievementKind(str, Enum):
    """成果类型。成果看板按这个分组。"""

    paper = "paper"  # 论文
    experiment = "experiment"  # 实验
    figure = "figure"  # 图表
    dataset = "dataset"  # 数据集
    code = "code"  # 代码 / 工具
    patent = "patent"  # 专利
    other = "other"  # 其他


class Achievement(Base):
    """一条被提名为「成果」的记录，用于成果看板与组会 PPT 生成。"""

    __tablename__ = "achievements"
    __table_args__ = (
        # 看板查询：某人的成果，按展示顺序
        Index("ix_achievements_owner_order", "owner_id", "display_order"),
        Index("ix_achievements_owner_kind", "owner_id", "kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    #: 所属研究方向（可空 = 未分类）。B2-9（2026-12-04）
    #:
    #: 与 `Document.project_id` 同一口径：**数据库层不建约束**（SQLite 加约束
    #: 需重建表，且默认不强制），删方向时由 `project_service.delete_project`
    #: 在应用层置空 —— 写在应用层才能被测试守住，换库行为也一致。
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("research_projects.id"), nullable=True
    )

    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default=AchievementKind.other.value, index=True
    )

    # 展示标题：独立于源记录，因为看板上要用更精炼的措辞
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 指向源记录的弱引用（都可空，因为成果可能手工新建）
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    paper_draft_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("paper_drafts.id", ondelete="SET NULL"), nullable=True
    )
    experiment_record_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("experiment_records.id", ondelete="SET NULL"), nullable=True
    )

    # 图表文件引用（kind=figure 时用）
    figure_key: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # 关键数据点，PPT 生成时直接引用：[{"label": "抗拉强度", "value": "420 MPa"}]
    highlights: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )

    # 是否放进组会 PPT；display_order 影响 PPT 页序
    include_in_ppt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Achievement {self.kind} {self.title!r}>"
