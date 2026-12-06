"""引用网络入口（B3-23）：以一篇文献为中心，画出它的引用 / 被引邻居。

## 这是「做了但接不上」的第六例

`services/sources/citations.py`（Crossref `message.reference`、S2 的 references/citations）
与 `services/citation_graph.py`（深度封顶、失败明细、去重）都早就在，
`/library/citation-expand` 也在 —— 但它只服务于「勾选入库」那一个动作。
**没有任何地方能看见「这篇文献引了谁」**，而这正是研究生最常做的一件事：
从一篇好文章滚出一片。

## 为什么放在 `/library` 下，不复用 `/search`

种子是**库里的某篇文献**，不是检索命中（命中可能是没入库的候选）。
按文档 id 取，权限口径直接复用 `library.get_visible`，与详情页一致。

## 为什么节点数有上限

引文网络是稠密图：一篇综述有 200 条参考文献，全画出来是一团线。
默认 20 个邻居（够看清「这篇的方向」），`limit` 最大 40 —— 再多就该去
「引文扩展」里勾选入库，而不是在图上找。

## 为什么种子没有 DOI 时要单独说清

Crossref 的参考文献按 DOI 反查；种子没有 DOI 就查不到。
`expand_citations` 会把这类失败放进 `failed`（`kind=no_doi`），
但那条文案是「种子名 + 源 + 原因」，直接甩给用户看不出「该补 DOI」。
这里再判断一次：一个节点都没出来且种子的 DOI 为空 → 给一条明确的前置说明。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.document import Document
from app.models.user import User
from app.schemas.citation_graph import CitationGraphResponse, GraphLink, GraphNode
from app.services import citation_graph, library
from app.services.sources import citations as citations_source

router = APIRouter(prefix="/library", tags=["引用网络"])

#: 邻居数上限。20 是「一眼能看懂」的量；40 是「还看得清」的量。
MAX_NEIGHBORS = 40
DEFAULT_NEIGHBORS = 20

_DIRECTION_LABEL = {
    citations_source.DIRECTION_REFERENCES: "引用了",
    citations_source.DIRECTION_CITATIONS: "被引用",
}


@router.get(
    "/documents/{document_id}/citation-graph",
    response_model=CitationGraphResponse,
    summary="以这篇文献为中心的引用网络（B3-23）",
)
def document_citation_graph(
    document_id: uuid.UUID,
    request: Request,
    direction: str = Query(
        default=citations_source.DIRECTION_REFERENCES,
        description="references（它引用的）/ citations（引用它的）",
    ),
    limit: int = Query(default=DEFAULT_NEIGHBORS, ge=1, le=MAX_NEIGHBORS),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CitationGraphResponse:
    """返回 `种子 + 邻居 + 边`。

    **只产出结构，不写库**：与 `/citation-expand` 同一约束 ——
    「点一下看看它引了谁」不该改变库里的任何东西。要入库走勾选那条路。
    """
    if direction not in (citations_source.DIRECTION_REFERENCES, citations_source.DIRECTION_CITATIONS):
        raise ApiError(
            422,
            "DIRECTION_INVALID",
            "方向只能是 references（它引用的）或 citations（引用它的）",
        )

    document = library.get_visible(db, current_user, document_id)

    # 邻居里哪些已经在库里 —— 前端据此把节点做成可点击的（B3-24 要跳详情）。
    # 一次查全库而不是逐个判：候选最多 40 个，逐个查是 40 次往返。
    in_library: dict[str, str] = {
        str(key): str(doc_id)
        for key, doc_id in db.execute(
            select(Document.dedup_key, Document.id).where(library.visible_condition(current_user))
        ).all()
    }

    result = citation_graph.expand_citations(
        db,
        actor=current_user,
        seeds=[document],
        direction=direction,
        depth=1,
        per_seed=limit,
    )

    seed_node = GraphNode(
        id=f"doc:{document.id}",
        label=(document.title or "").strip() or "未命名文献",
        kind="seed",
        year=document.year,
        venue=document.venue,
        in_library=True,
        document_id=str(document.id),
    )

    nodes: list[GraphNode] = []
    links: list[GraphLink] = []
    label = _DIRECTION_LABEL[direction]
    for candidate in result["candidates"][:limit]:
        key = str(candidate["key"])
        document_id_of = in_library.get(key)
        nodes.append(
            GraphNode(
                id=key,
                label=(candidate.get("title") or "").strip() or "未命名文献",
                kind="candidate",
                year=candidate.get("year"),
                venue=candidate.get("venue"),
                in_library=document_id_of is not None,
                document_id=document_id_of,
            )
        )
        links.append(GraphLink(source=seed_node.id, target=key, label=label))

    failed = list(result["failed"])
    # 一个邻居都没有 + 种子没 DOI：把根本原因顶到最前面，
    # 而不是让用户从「Crossref no_doi」这种内部措辞里去猜。
    #
    # **同时去掉原有的 `no_doi` 条目**：`expand_citations` 对每个源各报一条
    # 「该文献没有 DOI」，加上我这条就是同一件事说了三遍 —— 三条一模一样的提示
    # 读起来像三个不同的故障。
    if not nodes and not (document.doi or "").strip():
        failed = [item for item in failed if item.get("kind") != "no_doi"]
        failed.insert(
            0,
            {
                "seed_title": seed_node.label,
                "source": "-",
                "reason": "这篇文献没有 DOI，无法按引文关系扩展。补上 DOI 后再试",
                "kind": "seed_without_doi",
            },
        )

    return CitationGraphResponse(
        seed=seed_node,
        nodes=nodes,
        links=links,
        direction=direction,
        failed=failed,
        truncated=bool(result["truncated"]),
    )
