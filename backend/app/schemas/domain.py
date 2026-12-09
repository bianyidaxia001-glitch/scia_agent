"""领域专属能力的请求 / 响应模型（FR5.1—FR5.4）。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.domain import EntityType, PlanStatus, RelationPredicate


class AnalyzeRequest(BaseModel):
    """触发文献分析（抽取参数 + 标注缺陷）。"""

    document_ids: list[uuid.UUID] = Field(
        default_factory=list, description="为空则分析所有文献", max_length=500
    )


class ProcessParameterPublic(BaseModel):
    """工艺参数抽取结果。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    chunk_id: uuid.UUID | None
    canonical: str
    raw_term: str
    raw_text: str | None
    unit: str
    value_min: float | None
    value_max: float | None
    is_range: bool
    qualifier: str | None
    text_value: str | None
    materials: list[str]
    confidence: float
    outlier: bool
    char_start: int
    char_end: int
    sentence: str | None
    ext_version: str
    created_at: datetime
    display_value: str | None = None


class DefectAnnotationPublic(BaseModel):
    """缺陷标注结果。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    chunk_id: uuid.UUID | None
    canonical: str
    raw_term: str
    category: str
    negated: bool
    evidence_kind: str
    confidence: float
    char_start: int
    char_end: int
    sentence: str | None
    ext_version: str
    created_at: datetime


class ParameterQuality(BaseModel):
    """抽取质量概览（人工抽检抓手）。"""

    total: int
    with_value: int
    with_value_rate: float | None
    outliers: int
    low_confidence: int
    note: str


class AnalyzeResult(BaseModel):
    """分析结果汇总。"""

    documents: int
    parameters: int
    defects: int
    message: str


class GraphBuildResult(BaseModel):
    """建图结果（含人工锁定与合并映射的保留统计）。"""

    build_id: str
    documents_processed: int
    entities_created: int
    relations_created: int
    entity_total: int
    relation_total: int
    locked_entities_preserved: int = 0
    locked_relations_restored: int = 0
    locked_relations_dropped: int = 0
    merge_mappings_applied: int = 0
    merge_relations_moved: int = 0
    duration_ms: int
    #: 来源分布（B9-8）：{"lexicon": 186, "llm": 24, "merged": 3}
    sources: dict[str, int] = Field(default_factory=dict)
    #: 本体分布（B9-8）：{"additive": 92, "corporate_finance": 107, "generic": 1}
    ontologies: dict[str, int] = Field(default_factory=dict)
    message: str


class GraphStats(BaseModel):
    """图谱规模。"""

    entities_by_type: dict[str, int]
    entity_total: int
    relations_by_predicate: dict[str, int]
    relation_total: int
    locked_entities: int = 0
    locked_relations: int = 0
    merge_mappings: int = 0
    last_build: dict[str, Any] | None
    #: 当前实体的来源分布（实时算）。与 `last_build.sources` 可能不同：
    #: 后者是那次构建的快照，这个是现在的状态（手工改过来源时会不一致）。
    sources_now: dict[str, int] = Field(default_factory=dict)
    entity_target: int
    note: str


class GraphEntityPublic(BaseModel):
    """图谱实体。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    entity_type: EntityType
    canonical_name: str
    display_name: str
    attributes: dict[str, Any]
    mention_count: int
    document_count: int
    #: 抽取来源（B9-6）：`lexicon` / `llm` / `merged` / `manual`。
    #:
    #: **这一列之前漏了** —— B9-6 建了列、写了值，但 schema 不带它，
    #: 前端读 `source` 永远是 undefined，界面上「这条是词典还是模型抽的」根本显示不出来。
    #: 2026-12-09 端到端验收时才发现（单测只测了 DB 层，没测 API 序列化）。
    source: str = "lexicon"
    locked: bool = False
    lock_note: str | None = None


class EntityBrief(BaseModel):
    """实体摘要（用于关系两端）。"""

    id: uuid.UUID
    type: str
    name: str
    mentions: int


class RelationBrief(BaseModel):
    """关系摘要。"""

    relation_id: uuid.UUID
    predicate: str
    polarity: int
    support_count: int
    confidence: float
    other: EntityBrief | None


class EntityNeighbors(BaseModel):
    """邻居查询结果。"""

    entity: EntityBrief
    outgoing: list[RelationBrief]
    incoming: list[RelationBrief]


# ---------------- 实体模块与双向链接（FR5.3 增强） ----------------


class EntityRef(BaseModel):
    """实体引用（含展示名与计数，供链接跳转使用）。"""

    id: str
    type: str
    name: str
    canonical_name: str | None = None
    mentions: int
    documents: int | None = None
    locked: bool = False
    lock_note: str | None = None


class EntityRelationLink(BaseModel):
    """一条带方向与证据的链接。"""

    relation_id: str
    direction: str
    predicate: str
    polarity: int
    support_count: int
    confidence: float
    bidirectional: bool
    locked: bool = False
    evidence: list[dict[str, Any]]
    other: EntityRef | None


class EntityDetail(BaseModel):
    """实体模块详情。"""

    entity: EntityRef
    attributes: dict[str, Any]
    outgoing_count: int
    incoming_count: int
    bidirectional_count: int
    degree: int
    created_at: str
    updated_at: str


class EntityLinks(BaseModel):
    """实体链接全貌：正向链接 + 反向链接（backlinks）。"""

    entity: EntityRef
    attributes: dict[str, Any]
    forward: list[EntityRelationLink]
    backward: list[EntityRelationLink]
    bidirectional_count: int
    note: str


class BacklinkGroup(BaseModel):
    """按来源实体聚合的反向链接。"""

    entity: EntityRef
    relation_count: int
    bidirectional: bool
    relations: list[dict[str, Any]]


class EntityBacklinks(BaseModel):
    """反向链接视图。"""

    entity: EntityRef
    backlink_count: int
    bidirectional_count: int
    backlinks: list[BacklinkGroup]
    note: str


class EntityCreate(BaseModel):
    """人工新建实体（管理员）。"""

    entity_type: EntityType
    display_name: str = Field(min_length=1, max_length=256)
    attributes: dict[str, Any] | None = None


class EntityUpdate(BaseModel):
    """人工更新实体（管理员）。"""

    display_name: str | None = Field(default=None, min_length=1, max_length=256)
    attributes: dict[str, Any] | None = None


class EntityMerge(BaseModel):
    """合并实体（管理员）：把 `source_id` 并入**路径参数指定的目标实体**。"""

    source_id: uuid.UUID
    note: str | None = Field(default=None, max_length=255, description="合并原因（可选）")


class EntityLockRequest(BaseModel):
    """锁定/解锁实体（管理员）。"""

    locked: bool
    note: str | None = Field(default=None, max_length=255, description="锁定说明（可选）")


class RelationLockRequest(BaseModel):
    """锁定/解锁关系（管理员）。"""

    locked: bool


class MergeMappingPublic(BaseModel):
    """合并映射（source 名称 → target 名称，跨重建生效）。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    entity_type: str
    source_display_name: str
    target_display_name: str
    note: str | None
    created_at: datetime


class RelationCreate(BaseModel):
    """人工新增关系（管理员，双向链接构建入口）。"""

    subject_id: uuid.UUID
    predicate: RelationPredicate
    object_id: uuid.UUID
    polarity: int = Field(default=0, ge=-1, le=1)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    note: str | None = Field(default=None, max_length=500)
    document_id: uuid.UUID | None = None


class MutationResult(BaseModel):
    """人工维护操作结果（统一返回，便于前端提示影响面）。"""

    ok: bool = True
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)


class PathEdge(BaseModel):
    """路径上的一条边。"""

    predicate: str
    polarity: int


class PathResult(BaseModel):
    """路径查询结果。"""

    hops: int
    edges: list[PathEdge]
    path: list[str]
    source: str
    target: str


class MaterialProfile(BaseModel):
    """材料画像（推理式连接结果）。"""

    material: str
    processes: list[dict[str, Any]]
    parameters: list[dict[str, Any]]
    defects: list[dict[str, Any]]
    properties: list[dict[str, Any]]


class ParameterEffects(BaseModel):
    """某参数对缺陷 / 性能的影响聚合。"""

    parameter: str
    defects: list[dict[str, Any]]
    properties: list[dict[str, Any]]
    note: str


class PlanRecommendRequest(BaseModel):
    """按目标性能推荐参数组合。"""

    target_property: str = Field(min_length=1, max_length=64, description="如：致密度 / 抗拉强度")
    target_value: float | None = Field(default=None, description="目标阈值，如 99.0")
    material: str | None = Field(default=None, max_length=128, description="材料，如 Ti-6Al-4V")
    max_values: int = Field(default=12, ge=1, le=50)


class PlanEvaluateRequest(BaseModel):
    """人工可行性评估（5 分制，≥4 视为可行）。"""

    feasibility_score: int = Field(ge=1, le=5)
    note: str | None = Field(default=None, max_length=2000)


class ExperimentPlanPublic(BaseModel):
    """实验方案（推荐结果 + 人工评估）。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    material: str | None
    target_property: str
    target_value: float | None
    target_direction: str
    combinations: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    support_count: int
    confidence: float
    caveats: str | None
    status: PlanStatus
    feasibility_score: int | None
    evaluated_by: uuid.UUID | None
    evaluated_at: datetime | None
    evaluation_note: str | None
    created_at: datetime
    updated_at: datetime


class PlanStats(BaseModel):
    """方案可行性统计（FR5.4 验收口径）。"""

    total: int
    evaluated: int
    feasible: int
    feasible_rate: float | None
    target_rate: float
    note: str


__all__ = [
    "AnalyzeRequest",
    "AnalyzeResult",
    "DefectAnnotationPublic",
    "EntityBrief",
    "EntityNeighbors",
    "ExperimentPlanPublic",
    "GraphBuildResult",
    "GraphEntityPublic",
    "GraphStats",
    "MaterialProfile",
    "ParameterEffects",
    "ParameterQuality",
    "PathEdge",
    "PathResult",
    "PlanEvaluateRequest",
    "PlanRecommendRequest",
    "PlanStats",
    "ProcessParameterPublic",
    "RelationBrief",
]


class GraphNode(BaseModel):
    """可视化节点（D-1）。"""

    id: str
    name: str
    type: str
    degree: int = 0
    mentions: int = 0
    #: 这个实体最早出现在哪一年（B7-5）。`None` = 它参与的边都没有年份证据。
    #:
    #: 定义为「所连边里最早的那个年份」而不是「它自己被提及的最早年份」：
    #: 实体与文献之间没有关联表（`graph_entities` 只有 `document_count` 计数），
    #: 唯一能落到具体文献的是 `graph_relations.evidence`。
    first_year: int | None = None


class GraphEdge(BaseModel):
    """可视化边。"""

    id: str
    source: str
    target: str
    predicate: str
    bidirectional: bool = False
    support_count: int = 0
    #: 支撑这条关系的文献里最早的一年（B7-5）。`None` = 无年份证据。
    first_year: int | None = None


class GraphYearBucket(BaseModel):
    """某一年有多少条关系（B7-5 滑块刻度用）。"""

    year: int
    relations: int


class GraphYears(BaseModel):
    """年份索引。给滑块的两个用途：定上下界、画每年的量。"""

    buckets: list[GraphYearBucket] = Field(default_factory=list)
    #: 有年份证据的关系总数（滑块直方图的分母）
    relations_with_year: int = 0
    #: 落在最早/最晚之间的连续区间（含端点）。`None` 表示一条都没有
    year_from: int | None = None
    year_to: int | None = None
    #: 没有年份证据的关系数。如实返回，不把它们算进任何年份 ——
    #: 塞进「最早那一年」会让早期凭空多出一批边。
    relations_without_year: int = 0


class GraphSubgraph(BaseModel):
    """子图响应；truncated 表示是否因规模上限被截断。"""

    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    center_id: str | None = None
    truncated: bool = False
    total_nodes: int = 0
    total_edges: int = 0
    limit: int = 80
