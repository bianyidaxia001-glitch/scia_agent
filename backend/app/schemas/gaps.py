"""研究空白发现器（P5，2026-12-16）的响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class GapEntityBrief(BaseModel):
    """候选里的一个实体（或一个共同邻居）。"""

    id: str
    name: str
    entity_type: str
    document_count: int


class GapCandidate(BaseModel):
    """一条空白候选：两个实体 + 共同邻居 + 文献数。"""

    left: GapEntityBrief
    right: GapEntityBrief
    #: 共同邻居的总数（`common_neighbors` 最多列 6 个，多的看这个数）
    common_count: int
    #: 共同邻居（按各自文献数倒序，最多 6 个）
    common_neighbors: list[GapEntityBrief]
    #: 两者文献数之和（排序用的「各自文献数」）
    document_total: int
    #: 一句话：X 与 Y 之间还没有直接关系边（共同关联：A、B）
    reason: str


class GraphGapsResponse(BaseModel):
    candidates: list[GapCandidate] = Field(default_factory=list)
    #: 满足 `min_common` 的候选**总数**（截断前）—— 前端显示「27 组候选取前 10」
    total_candidates: int
    entity_total: int
    relation_total: int
    min_common: int
    limit: int
    #: 固定说明（不下结论）
    note: str
