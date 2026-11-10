"""主题聚类与热点发现的响应模型（A-3）。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class TopicCluster(BaseModel):
    """一个主题簇。"""

    label: str = Field(description="代表词（簇内出现文献最多的标签）")
    keywords: list[str] = Field(default_factory=list, description="展示用关键词")
    all_terms: list[str] = Field(default_factory=list, description="簇内全部标签")
    doc_count: int = Field(description="覆盖的文献数")
    doc_ids: list[str] = Field(default_factory=list, description="文献 id（最多 50 条）")
    heat: float = Field(description="热度，口径见响应中的 note")
    avg_terms: float = Field(description="簇内文献平均命中标签数，用于判断簇是否松散")


class TopicClusterResult(BaseModel):
    documents: int = Field(description="参与统计的可见文献总数")
    labeled: int = Field(default=0, description="其中带标签的文献数")
    unlabeled: int = Field(default=0, description="无标签、无法参与聚类的文献数")
    terms: int = Field(default=0, description="进入聚类的高频标签数")
    clusters: list[TopicCluster] = Field(default_factory=list)
    isolated_documents: int = Field(default=0, description="只命中单个孤立标签的文献数")
    note: str = Field(description="口径说明；无结果时说明原因")
