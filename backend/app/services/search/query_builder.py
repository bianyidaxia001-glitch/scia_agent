"""查询构造（FR1.1）。

把关键词组翻译为与具体源无关的规范化查询（SourceQuery），再由各源适配器格式化为自己的查询串。
语义（可解释）：
- keywords 中每个词各自成为一个词项组；
- synonyms 中每个列表是一个同义词组，**组内 OR**；
- 词项组之间按 boolean_logic 组合（AND / OR）。
"""

from app.models.search import KeywordGroup
from app.services.sources.base import SourceQuery

MAX_GROUPS = 12
MAX_TERMS_PER_GROUP = 8


def build_term_groups(group: KeywordGroup) -> list[list[str]]:
    """由关键词与同义词构造词项组。"""
    groups: list[list[str]] = []

    for keyword in group.keywords or []:
        term = str(keyword).strip()
        if term:
            groups.append([term])

    for synonym in group.synonyms or []:
        if isinstance(synonym, list):
            cleaned = [str(item).strip() for item in synonym if str(item).strip()]
            if cleaned:
                groups.append(cleaned[:MAX_TERMS_PER_GROUP])
        elif str(synonym).strip():
            groups.append([str(synonym).strip()])

    return groups[:MAX_GROUPS]


def describe_query(group: KeywordGroup) -> str:
    """生成人类可读的规范化查询表达式（用于界面展示与日志核对）。"""
    groups = build_term_groups(group)
    if not groups:
        return ""
    joiner = f" {group.boolean_logic} "
    return joiner.join("(" + " OR ".join(items) + ")" for items in groups)


def build_source_query(group: KeywordGroup, *, limit: int) -> SourceQuery:
    """构造规范化查询对象（各源适配器再按自身能力裁剪）。"""
    return SourceQuery(
        term_groups=build_term_groups(group),
        logic=group.boolean_logic,
        authors=[str(a).strip() for a in (group.authors or []) if str(a).strip()],
        venues=[str(v).strip() for v in (group.venues or []) if str(v).strip()],
        year_from=group.year_from,
        year_to=group.year_to,
        limit=limit,
    )
