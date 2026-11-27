"""片段检索与分块的请求 / 响应模型（FR2.3 基础 / FR2.5 引用来源）。"""

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

MIN_YEAR = 1800
MAX_YEAR = 2100


class RagSearchRequest(BaseModel):
    """片段级检索请求。"""

    query: str = Field(min_length=1, max_length=500, description="检索词（中英文均可）")
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    tag: str | None = Field(default=None, max_length=64)
    project_id: uuid.UUID | None = Field(
        default=None, description="只在某个研究方向的文献里检索；不传 = 全库"
    )
    year: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    limit: int = Field(default=10, ge=1, le=50)
    allow_expansion: bool = Field(
        default=True,
        description="是否启用跨语言查询扩展（中文问题映射为英文检索词）",
    )
    deep_rewrite: bool = Field(
        default=True,
        description=(
            "词表未覆盖时是否调用大模型把中文问题改写成英文检索词。"
            "**2026-11-27 从默认关闭改为默认开启**，依据是实测："
            "口语化查询「打印件内部有空洞怎么办」不开改写时第 1 位是一篇金融文献，"
            "开了之后目标文献升到第 1 位（口语化评测集 MRR 0.667 → 0.733）。"
            "代价：只有**未命中领域词表**的查询才多约 1.4 秒并按次计费，"
            "命中词表的查询仍是 0 额外延迟。改写有 5 秒独立超时且不重试，"
            "失败自动降级为按原查询检索，不会让检索失败。"
        ),
    )


class ChunkHitPublic(BaseModel):
    """命中的片段（含引用可定位信息）。"""

    citation_key: str = Field(description="稳定引用键：文档ID#块序号")
    chunk_id: uuid.UUID
    chunk_index: int
    document_id: uuid.UUID
    document_title: str
    authors: list[str]
    year: int | None
    venue: str | None
    char_start: int = Field(description="片段在原文中的起始字符偏移（可溯源定位）")
    char_end: int
    snippet: str
    snippet_start: int
    score: float
    matched_terms: list[str]


class RagSearchResponse(BaseModel):
    """片段检索结果。"""

    query: str
    backend: str = Field(description="当前检索后端：keyword（BM25/向量混合检索待 Docker 环境）")
    total: int
    # 跨语言查询扩展的如实记录（未启用或无需扩展时为 None）
    query_expansion: dict | None = Field(
        default=None, description="查询扩展说明：mode / added_terms / matched_terms / note"
    )
    items: list[ChunkHitPublic]


class ChunkPublic(BaseModel):
    """分块明细。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    chunk_index: int
    text: str
    char_start: int
    char_end: int
    char_count: int
    source: str = Field(description="分块来源：pdf（原文）或 metadata（仅元数据+摘要）")


class ChunkListResponse(BaseModel):
    """某篇文献的分块列表。"""

    document_id: uuid.UUID
    document_title: str
    source: str | None
    count: int
    items: list[ChunkPublic]


class ReindexResponse(BaseModel):
    """重建分块的结果。"""

    document_id: uuid.UUID
    chunks: int
    message: str


class RagCapability(BaseModel):
    """检索能力说明（前端用于如实展示当前能力与缺口）。"""

    backend: str
    keyword_search: bool
    vector_search: bool
    hybrid_search: bool
    notes: str
    chunk_size: int
    chunk_overlap: int
    extra: dict[str, Any] = Field(default_factory=dict)
