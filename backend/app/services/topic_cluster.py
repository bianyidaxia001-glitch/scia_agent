"""主题聚类与热点发现（A-3）。

## 算法选择：为什么是共现 + 连通分量

文献标签天然构成一个"词—文献"二部图。常见做法有三类：

1. TF-IDF + KMeans：需要向量化，词表一变簇就漂移，且 K 要人工定；
2. LDA 主题模型：需要 gensim/sklearn，依赖重、结果难向非技术评审解释；
3. **共现图 + 连通分量**：无依赖、结果可完全复现、每个簇能追溯到具体文献。

本项目选 3。代价是它只能发现"彼此有共现关系"的紧密群，发现不了"共享隐含语义但从不共现"
的词——这正是向量方法的优势，也正好对应 risk-register R28 记录的混合检索缺口。
这里不假装自己做到了语义聚类。

## heat 的口径（不使用未定义的黑箱分数）

`heat = doc_count`，即该簇覆盖的文献数。刻意不做加权组合：
- 加权需要给"文献数"和"关键词数"配权重，而任何权重都是拍脑袋；
- 单一可解释指标比复合分数更适合汇报场景——被问"这个热度怎么算的"时能一句话答完。

簇内 `avg_terms` 单独给出，供需要时自行判断"是大簇还是松散簇"。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.user import User
from app.services import library

logger = logging.getLogger(__name__)

# 参与统计的文献上限：主题聚类是全局统计，不需要扫全库；上限保证响应时间可控
MAX_DOCUMENTS = 800
# 进入聚类的词数上限：共现矩阵是 O(n²)，词太多会变慢且簇会糊成一坨
MAX_TERMS = 40
# 一个词至少出现在几篇文献里才算"主题词"，否则是个人随手打的标签
MIN_DOC_FREQUENCY = 2
# 簇内关键词展示数量
TOP_KEYWORDS_PER_CLUSTER = 6
MAX_CLUSTERS = 15


def cluster_topics(
    db: Session,
    *,
    user: User,
    max_documents: int = MAX_DOCUMENTS,
    max_terms: int = MAX_TERMS,
    min_doc_frequency: int = MIN_DOC_FREQUENCY,
) -> dict[str, Any]:
    """对当前用户可见文献的标签做共现聚类。

    返回 `clusters` 按覆盖文献数降序；`note` 里写明口径，供前端直接展示，
    避免"热度"变成一个没人说得清的数字。
    """
    documents = list(
        db.scalars(
            select(Document)
            .where(library.visible_condition(user))
            .order_by(Document.created_at.desc())
            .limit(max_documents)
        ).all()
    )

    # 只保留有标签的文献：没有标签的文献无法参与共现，计入 unlabeled 单独说明
    doc_terms: dict[str, set[str]] = {}
    unlabeled = 0
    for document in documents:
        terms = _parse_tags(document.tags_text)
        if not terms:
            unlabeled += 1
            continue
        doc_terms[str(document.id)] = terms

    if not doc_terms:
        return {
            "documents": len(documents),
            "unlabeled": unlabeled,
            "terms": 0,
            "clusters": [],
            "note": "当前可见文献均无标签，无法做主题聚类。给文献打标签后即可生成。",
        }

    # 词频：出现在多少篇文献里
    frequency: dict[str, int] = {}
    for terms in doc_terms.values():
        for term in terms:
            frequency[term] = frequency.get(term, 0) + 1

    candidates = [
        term
        for term, count in sorted(frequency.items(), key=lambda kv: (-kv[1], kv[0]))
        if count >= min_doc_frequency
    ][:max_terms]

    if len(candidates) < 2:
        return {
            "documents": len(documents),
            "unlabeled": unlabeled,
            "terms": len(candidates),
            "clusters": [],
            "note": (
                f"没有足够的高频标签（至少需要 2 个出现在 ≥{min_doc_frequency} 篇文献中的标签）。"
                "给更多文献打上相同标签后即可聚类。"
            ),
        }

    # 共现：两个词在同一篇文献的标签里同时出现即连边
    index = {term: i for i, term in enumerate(candidates)}
    adjacency: dict[int, set[int]] = {i: set() for i in range(len(candidates))}
    cooccurrence: dict[tuple[int, int], int] = {}
    for terms in doc_terms.values():
        present = [index[t] for t in terms if t in index]
        for i in range(len(present)):
            for j in range(i + 1, len(present)):
                a, b = sorted((present[i], present[j]))
                cooccurrence[(a, b)] = cooccurrence.get((a, b), 0) + 1
                adjacency[a].add(b)
                adjacency[b].add(a)

    components = _connected_components(adjacency)

    clusters: list[dict[str, Any]] = []
    single_term_docs = 0
    for component in components:
        terms = [candidates[i] for i in component]
        if len(terms) == 1:
            # 孤立词不成主题，但它的文献数要单独交代，不能让总数对不上
            single_term_docs += _count_documents(doc_terms, terms)
            continue
        doc_ids = _documents_containing(doc_terms, terms)
        terms.sort(key=lambda t: (-frequency[t], t))
        clusters.append(
            {
                "label": terms[0],
                "keywords": terms[:TOP_KEYWORDS_PER_CLUSTER],
                "all_terms": terms,
                "doc_count": len(doc_ids),
                "doc_ids": doc_ids[:50],
                "heat": len(doc_ids),
                "avg_terms": round(
                    sum(len(doc_terms[d] & set(terms)) for d in doc_ids) / max(len(doc_ids), 1), 2
                ),
            }
        )

    clusters.sort(key=lambda c: (-c["doc_count"], c["label"]))
    clusters = clusters[:MAX_CLUSTERS]

    return {
        "documents": len(documents),
        "labeled": len(doc_terms),
        "unlabeled": unlabeled,
        "terms": len(candidates),
        "clusters": clusters,
        "isolated_documents": single_term_docs,
        "note": (
            "热度 = 该主题簇覆盖的文献数；聚类依据是标签共现关系，"
            "只能发现共同出现的主题，不具备语义相似能力（向量检索见 R28）。"
        ),
    }


def _parse_tags(tags_text: str | None) -> set[str]:
    """解析 `|tag1|tag2|` 形式的标签串。"""
    if not tags_text:
        return set()
    return {part for part in tags_text.split("|") if part}


def _connected_components(adjacency: dict[int, set[int]]) -> list[list[int]]:
    """并查集求连通分量；用最小下标做代表元保证结果顺序稳定。"""
    parent = {node: node for node in adjacency}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for node, neighbours in adjacency.items():
        for neighbour in neighbours:
            union(node, neighbour)

    groups: dict[int, list[int]] = {}
    for node in adjacency:
        groups.setdefault(find(node), []).append(node)
    return [sorted(group) for _, group in sorted(groups.items())]


def _documents_containing(doc_terms: dict[str, set[str]], terms: list[str]) -> list[str]:
    term_set = set(terms)
    return [doc_id for doc_id, tags in doc_terms.items() if tags & term_set]


def _count_documents(doc_terms: dict[str, set[str]], terms: list[str]) -> int:
    return len(_documents_containing(doc_terms, terms))
