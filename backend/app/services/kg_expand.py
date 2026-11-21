"""扩展词接口的取词逻辑（KG 任务书第 5 步）：查询 → 相关实体 → 可检索英文扩展词。

## 与 graph_expansion.expand_from_graph 的关系（为什么不直接调它）

`graph_expansion`（组长范围，禁改）只认 **display_name 字面命中**，且英文词只有两个来源
（实体名本身是英文 / 查双语词表）。本模块在它之上补了两件事，正好对应任务书验收：

1. **别名也参与命中**：实体 `attributes["aliases"]` 里的中文变体（选区激光熔化）和英文写法
   （SLM）都能命中查询——这是第 2/4 步补的数据第一次被消费的地方；
2. **别名里的英文直接作为扩展词**：`in situ monitoring` 这类「文献实际写法」
   不依赖词表，词表没收录也能供货。

## 匹配细节

- **去空白匹配**：查询「ESG 投资」与实体「ESG投资」（display 无空格）必须能对上，
  所以匹配在「去掉全部空白后的小写串」上进行；英文别名的空格同样压掉再比，
  避免 CJK 无空格书写习惯漏配。
- **最长优先 + 已占用字符不重复命中**：与 `graph_expansion._match_entities` 同策略，
  防止「孔隙」抢走「孔隙率」的前半截。
- **变体去重**：`in-situ monitoring` 与 `in situ monitoring` 归一化后相同，只留先出现的写法，
  不浪费扩展词预算。
- **邻居贡献**：命中实体的关系邻居沿用 `graph_expansion._neighbors`（置信度排序、限流），
  邻居取词口径与自身一致（ascii 名 / 词表 / 别名）。

## 边界

只读，不写库、不调模型、确定性输出——同一查询永远同一批词，评测可复跑。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import GraphEntity
from app.services import graph_expansion
from app.services.query_expansion import bilingual_index

#: 接口默认返回的扩展词上限。组长侧会把本接口的输出与词表扩展合并，
#: 预算由那边控制，这里给一个宽松但有限的上限。
DEFAULT_LIMIT = 6


def _squash(text: str) -> str:
    """匹配用：小写 + 去掉全部空白（CJK 与英文混排都能对上）。"""
    return "".join((text or "").lower().split())


def _term_key(term: str) -> str:
    """去重用：连字符视同空格，其余压缩掉（in-situ == in situ）。"""
    return _squash(term.replace("-", " "))


def _entity_surfaces(entity: GraphEntity) -> list[str]:
    """实体可命中的表面形式：display_name 优先，其次 aliases。"""
    surfaces = []
    if entity.display_name:
        surfaces.append(entity.display_name)
    attrs = entity.attributes or {}
    for alias in attrs.get("aliases", []) or []:
        if alias and alias not in surfaces:
            surfaces.append(alias)
    return surfaces


def _entity_terms(entity: GraphEntity, index: dict[str, tuple[str, ...]]) -> list[str]:
    """实体自身的英文检索词：ascii 别名/名称优先，其次双语词表。"""
    terms: list[str] = []
    for surface in _entity_surfaces(entity):
        if surface.isascii():
            terms.append(surface)
    name = entity.canonical_name or ""
    if name and not name.isascii():
        terms.extend(index.get(name, ()))
    return terms


def _match_entities(db: Session, query: str) -> list[GraphEntity]:
    """在查询里找实体：display_name 与 aliases 都参与，最长优先、字符不重复占用。"""
    text = _squash(query)
    if not text:
        return []

    entities = list(db.execute(select(GraphEntity)).scalars())
    # (压缩后的表面串, 实体)，最长优先
    candidates: list[tuple[str, GraphEntity]] = []
    for entity in entities:
        for surface in _entity_surfaces(entity):
            sq = _squash(surface)
            if len(sq) >= 2:
                candidates.append((sq, entity))
    candidates.sort(key=lambda x: len(x[0]), reverse=True)

    consumed = [False] * len(text)
    matched: list[GraphEntity] = []
    seen_ids: set = set()
    for sq, entity in candidates:
        if entity.id in seen_ids:
            continue
        start = text.find(sq)
        if start < 0:
            continue
        if any(consumed[start : start + len(sq)]):
            continue
        for pos in range(start, start + len(sq)):
            consumed[pos] = True
        seen_ids.add(entity.id)
        matched.append(entity)
    return matched


def expand_terms(db: Session, query: str, *, limit: int = DEFAULT_LIMIT) -> list[str]:
    """查询 → 扩展词列表（去重、保序、有上限）。纯函数口径，可复跑。"""
    text = (query or "").strip()
    if not text:
        return []

    matched = _match_entities(db, text)
    if not matched:
        return []

    index = bilingual_index()
    terms: list[str] = []
    seen: set[str] = set()

    def _push(term: str) -> bool:
        key = _term_key(term)
        if not key or key in seen:
            return False
        seen.add(key)
        terms.append(term.strip())
        return len(terms) >= limit

    # 先命中实体、后邻居：与 graph_expansion 相同的优先级口径
    for entity in matched:
        for term in _entity_terms(entity, index):
            if _push(term):
                return terms

    for neighbor in graph_expansion._neighbors(db, [e.id for e in matched], graph_expansion.MAX_NEIGHBORS_PER_ENTITY):
        for term in _entity_terms(neighbor, index):
            if _push(term):
                return terms

    return terms
