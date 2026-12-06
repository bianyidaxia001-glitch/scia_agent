"""引用网络的图形结构（B3-23）。

## 与 `CitationExpandResult` 的区别

`/library/citation-expand` 返回的是**候选列表**（给用户勾选入库用），
形状是「一批文献」，没有边。

这个接口返回的是**图**：一个种子节点 + 它的引用/被引邻居 + 边。
两者不能共用一个响应模型 —— 列表关心「哪些还没入库」，图关心「谁连谁」。

## 为什么节点 id 不直接用 DOI

同一个 DOI 在库里可能已有一篇同名文献；前端点节点要跳详情时需要 `document_id`。
所以节点 id 用去重键（`doi:…` / 标题+年份），同时**额外带** `document_id`（若有）——
id 是图内的身份，`document_id` 是「能不能跳过去」，两件事分开。

## 边为什么带 `label`

「种子引用了 A」与「A 引用了种子」在图上长得一样，靠箭头方向区分不了
（力导向布局会旋转）。所以每条边带一句中文关系，tooltip 与读屏都能用。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class GraphNode(BaseModel):
    """图上的一个节点。"""

    #: 图内唯一 id（种子的 `doc:<uuid>` 或候选的去重键）
    id: str
    #: 显示用的短标签。**不截断** —— 截断由前端按画布宽度决定，
    #: 后端截了会让 tooltip 也读不全
    label: str
    #: `seed` 只有一个；其余是 `candidate`
    kind: str
    year: int | None = None
    venue: str | None = None
    #: 这条已经在文献库里（点节点可以跳详情）
    in_library: bool = False
    #: 在库里的那篇文献 id。`in_library` 为真时才有值
    document_id: str | None = None


class GraphLink(BaseModel):
    source: str
    target: str
    #: 中文关系，如「引用了」「被引用」
    label: str


class CitationGraphResponse(BaseModel):
    """一张种子图。"""

    seed: GraphNode
    nodes: list[GraphNode] = Field(default_factory=list, description="不含种子；种子在 `seed` 里")
    links: list[GraphLink] = Field(default_factory=list)
    #: 方向：`references`（种子引用的）/ `citations`（引用种子的）
    direction: str
    #: 各源失败明细，**不静默跳过**：用户要能看出「为什么只有 2 个邻居」
    failed: list[dict] = Field(default_factory=list)
    #: 是否因上限截断（引文网络很稠密，节点太多图上读不出东西）
    truncated: bool = False
