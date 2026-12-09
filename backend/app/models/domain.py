"""激光加工 / 增材制造领域模型（FR5.1—FR5.4）。

- `ProcessParameter`：工艺参数抽取结果（带字符锚点，可回溯原文片段）；
- `DefectAnnotation`：缺陷标注（区分「报告存在」与「报告被抑制/不存在」）；
- `GraphEntity` / `GraphRelation`：材料—工艺—参数—缺陷—性能知识图谱（实体 + 带证据的关系）；
- `GraphBuild`：建图记录（处理文献数、实体/关系增量、耗时），用于如实汇报图谱规模与性能；
- `ExperimentPlan`：按目标性能推荐出的参数组合 + 人工可行性评估记录（FR5.4 验收依据）。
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

# 抽取器版本：本体或规则变化时递增，便于区分历史抽取结果
EXTRACTOR_VERSION = "domain-v1"

#: 图谱实体/关系的抽取来源（B9-6）。
#:
#: 为什么单独一列而不是塞 `attributes`：`attributes` 装的是**分类属性**
#: （如 `{"category": "铝合金"}`），塞 source 会混语义；而且关系表没有
#: `attributes`，塞不进去关系级来源。
#:
#: 前端要能看出「这条是词典给的还是模型给的」——两者可信度不同，
#: 用户得能自己判断。
SOURCE_LEXICON = "lexicon"    # 词典抽出（确定性、可复现）
SOURCE_LLM = "llm"            # 模型抽出（有依据句，但关系层面不可复现）
SOURCE_MERGED = "merged"      # 同一实体被两边都抽到
SOURCE_MANUAL = "manual"      # 人工新建


class EntityType(str, Enum):
    """图谱实体类型。

    三套本体（2026-12-09 起加通用本体）：
    - 材料本体：material / process / parameter / parameter_value / defect / property / property_value
    - 金融本体：policy / market / subject / outcome / mechanism / theory / method
    - 通用本体：research_object / method / data / finding / metric / factor
      （`method` 与金融共用同一字符串，这是有意的：两边含义一致）

    并存而不是替换：每套都被各自的学科验收过，**新增一套不动旧的**。

    ## ⚠ 这个枚举是「读」的闸门，不是「写」的

    建图时 `GraphEntity.entity_type` 是 `String(24)`，写什么都不报错；
    但 `GraphEntityPublic` 用了本枚举做校验 —— **漏加一个值，
    所有返回实体的接口（`/graph/entities`、`/graph/subgraph`、`/graph/paths`）
    全部 500，前端图解页整页白屏**。

    2026-12-09 就这么炸过一次：B9 给 generic 加了 6 个类型、建图正常，
    但枚举没同步 → 加第一篇医学文献后整个图谱页 500。
    症状是「建图成功、页面白屏」，日志里只有 pydantic 的 enum 校验错误。

    所以：**加通用本体的类型必须同时改这里**，并由
    `test_generic_entity_types_are_accepted_by_api` 守着。
    """

    # ---- 材料本体
    material = "material"
    process = "process"
    parameter = "parameter"
    parameter_value = "parameter_value"
    defect = "defect"
    property = "property"
    property_value = "property_value"

    # ---- 金融本体（制度 → 市场 → 主体 → 结果，机制与理论做解释层）
    policy = "policy"
    market = "market"
    subject = "subject"
    outcome = "outcome"
    mechanism = "mechanism"
    theory = "theory"
    method = "method"

    # ---- 通用本体（任何学科，见 `services/domain/generic_ontology.py`）
    research_object = "research_object"    # 研究对象（物质/生物体/组织/系统/区域）
    data = "data"                          # 数据来源或样本
    finding = "finding"                    # 有方向的结论
    metric = "metric"                      # 量化指标
    factor = "factor"                      # 自变量 / 调节变量 / 外部条件


class RelationPredicate(str, Enum):
    """图谱关系谓词（材料—工艺—参数—缺陷—性能）。"""

    uses_process = "uses_process"          # 材料 → 工艺
    has_parameter = "has_parameter"        # 材料/工艺 → 参数
    has_value = "has_value"                # 参数 → 参数取值
    exhibits_defect = "exhibits_defect"    # 材料 → 缺陷
    has_property = "has_property"          # 材料 → 性能
    reported_value = "reported_value"      # 性能 → 性能取值
    influences = "influences"              # 参数 → 缺陷 / 性能（带极性）
    mitigates = "mitigates"                # 参数 → 缺陷（抑制）


class PlanStatus(str, Enum):
    """实验方案状态。"""

    draft = "draft"
    evaluated = "evaluated"


class ProcessParameter(Base):
    """工艺参数抽取结果（FR5.1）。"""

    __tablename__ = "process_parameters"
    __table_args__ = (
        Index("ix_process_parameters_canonical", "canonical"),
        Index("uq_process_parameters_anchor", "document_id", "canonical", "char_start", "char_end", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id"), nullable=False, index=True
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_chunks.id"), nullable=True
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)

    canonical: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_term: Mapped[str] = mapped_column(String(128), nullable=False)
    raw_text: Mapped[str | None] = mapped_column(String(512), nullable=True)
    unit: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    value_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_range: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    qualifier: Mapped[str | None] = mapped_column(String(16), nullable=True)
    text_value: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 同一分块内出现的材料（供 FR5.4 按材料过滤推荐依据）
    materials: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    outlier: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    sentence: Mapped[str | None] = mapped_column(Text, nullable=True)
    sentence_start: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    ext_version: Mapped[str] = mapped_column(String(32), nullable=False, default=EXTRACTOR_VERSION)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ProcessParameter {self.canonical}={self.value_min}~{self.value_max}{self.unit}>"


class DefectAnnotation(Base):
    """缺陷标注（FR5.2）。"""

    __tablename__ = "defect_annotations"
    __table_args__ = (
        Index("ix_defect_annotations_canonical", "canonical"),
        Index("ix_defect_annotations_kind", "evidence_kind"),
        Index("uq_defect_annotations_anchor", "document_id", "canonical", "char_start", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id"), nullable=False, index=True
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_chunks.id"), nullable=True
    )

    canonical: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_term: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="其他")
    negated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="observed")
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    sentence: Mapped[str | None] = mapped_column(Text, nullable=True)
    sentence_start: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    ext_version: Mapped[str] = mapped_column(String(32), nullable=False, default=EXTRACTOR_VERSION)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<DefectAnnotation {self.canonical} {self.evidence_kind}>"


class GraphEntity(Base):
    """图谱实体（FR5.3）。

    `locked=True` 表示该实体被人工锁定：重建图谱时**保留其存在与人工维护的名称/属性**，
    提取到的提及/文献计数按新语料重新累计（锁定只管元信息归属，不冻结统计）。
    """

    __tablename__ = "graph_entities"
    __table_args__ = (
        Index("uq_graph_entities_type_name", "entity_type", "normalized_name", unique=True),
        Index("ix_graph_entities_type", "entity_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(256), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(256), nullable=False)
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    #: 抽取来源（B9-6）：`lexicon` / `llm` / `merged` / `manual`。
    #:
    #: 默认 `lexicon` 而不是空：历史 186 个实体全部是词典抽出的（2026-12-09 之前
    #: 系统只有词典路径），所以迁移时的默认值就是事实，不是"猜"。
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SOURCE_LEXICON,
        server_default=SOURCE_LEXICON,
    )

    mention_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    document_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 人工锁定：重建图谱时保留该实体（避免人工维护成果被派生数据覆盖）
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    lock_note: Mapped[str | None] = mapped_column(String(255), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<GraphEntity {self.entity_type}:{self.display_name} locked={self.locked}>"


class GraphRelation(Base):
    """图谱关系（带证据与极性）。

    `locked=True` 表示该关系为人工维护（新建即锁定）：重建图谱时按端点名称重新挂载后保留。
    """

    __tablename__ = "graph_relations"
    __table_args__ = (
        Index("uq_graph_relations_triple", "subject_id", "predicate", "object_id", unique=True),
        Index("ix_graph_relations_predicate", "predicate"),
        Index("ix_graph_relations_object", "object_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    subject_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("graph_entities.id"), nullable=False, index=True
    )
    object_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("graph_entities.id"), nullable=False
    )
    predicate: Mapped[str] = mapped_column(String(32), nullable=False)
    # 极性：+1 提升/加剧，-1 降低/抑制，0 中性
    polarity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    support_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    evidence: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    #: 抽取来源（B9-6），同实体那一列。默认 `lexicon` 与历史数据一致。
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SOURCE_LEXICON,
        server_default=SOURCE_LEXICON,
    )

    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<GraphRelation {self.predicate} polarity={self.polarity} locked={self.locked}>"


class GraphMergeMapping(Base):
    """实体合并映射（人工合并的可持久化表达）。

    以「类型 + 归一化名称」记录 source → target，而不是实体 id：重建图谱会重建实体行
    （id 变化），按名称解析才能在重建后继续生效。同名 source 再次合并时覆盖（upsert）。
    """

    __tablename__ = "graph_merge_mappings"
    __table_args__ = (
        Index("uq_graph_merge_source", "entity_type", "source_normalized_name", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)

    source_normalized_name: Mapped[str] = mapped_column(String(256), nullable=False)
    source_display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    target_normalized_name: Mapped[str] = mapped_column(String(256), nullable=False)
    target_display_name: Mapped[str] = mapped_column(String(256), nullable=False)

    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<GraphMergeMapping {self.source_display_name} → {self.target_display_name}>"


class GraphBuild(Base):
    """建图记录（如实汇报规模与耗时）。"""

    __tablename__ = "graph_builds"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    documents_processed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    entities_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    entities_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    relations_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    relations_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    entity_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    relation_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="success")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: 本次构建的来源分布（B9-8）：`{"lexicon": 186, "llm": 24, "merged": 3}`。
    #:
    #: 为什么记在构建记录上而不是每次从 `graph_entities` 现算：
    #: 图谱是**整体重建**的，现算只能看到「当前」分布。要回答
    #: 「从 12-09 加了 LLM 抽取之后，模型贡献了多少节点」必须按次留存。
    #:
    #: 为什么是 JSON 而不是三列：来源种类会增（将来可能有 hybrid），
    #: 三列固定宽度会逼着每次加来源都改表。
    sources: Mapped[dict[str, int] | None] = mapped_column(JSON, nullable=True)

    #: 本次构建涉及的本体（`{"additive": 91, "corporate_finance": 107, "generic": 1}`）。
    #: 判「这次建图到底用了哪几套词典/模型」用 —— 尤其能看出第三学科有没有真的进 generic。
    ontologies: Mapped[dict[str, int] | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<GraphBuild docs={self.documents_processed} entities={self.entity_total}>"


class ExperimentPlan(Base):
    """实验设计辅推荐方案与人工评估（FR5.4）。"""

    __tablename__ = "experiment_plans"
    __table_args__ = (Index("ix_experiment_plans_property", "target_property"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False, index=True)

    material: Mapped[str | None] = mapped_column(String(128), nullable=True)
    target_property: Mapped[str] = mapped_column(String(64), nullable=False)
    target_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_direction: Mapped[str] = mapped_column(String(24), nullable=False, default="higher_better")

    # 推荐参数组合与依据（含组内每条参数的文献支持度与证据）
    combinations: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    evidence: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    support_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    caveats: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(16), nullable=False, default=PlanStatus.draft.value)
    feasibility_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evaluated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    evaluation_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ExperimentPlan {self.target_property} {self.status}>"
