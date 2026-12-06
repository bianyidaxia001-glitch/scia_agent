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


def describe_query(group: KeywordGroup, *, relax: bool = False) -> str:
    """生成人类可读的规范化查询表达式（用于界面展示与日志核对）。

    `relax=True` 时与 `build_source_query` 保持同一口径（AND→OR），
    否则界面上的预览与真正发出去的查询会不一致 —— 用户点了「放宽再试」
    却看到预览里还是 AND，会以为没生效。
    """
    groups = build_term_groups(group)
    if not groups:
        return ""
    joiner = f" {_effective_logic(group, relax)} "
    return joiner.join("(" + " OR ".join(items) + ")" for items in groups)


def _effective_logic(group: KeywordGroup, relax: bool) -> str:
    """放宽时把 AND 改成 OR（只在「多个词项组」时有意义）。

    为什么不改 OR → AND：那会让结果更少，而放宽的目的是**更多**。
    也不改关键词本身（那等于替用户改课题），只改「词之间怎么组合」。
    """
    logic = str(group.boolean_logic or "AND").upper()
    if not relax:
        return logic
    if logic == "AND" and len(build_term_groups(group)) > 1:
        return "OR"
    return logic


def build_source_query(
    group: KeywordGroup, *, limit: int, relax: bool = False
) -> SourceQuery:
    """构造规范化查询对象（各源适配器再按自身能力裁剪）。

    `relax=True` 是「一键放宽」的实现：**只放宽两处，且不写回关键词组**——
    - 年份限制清空（最常见的「0 条」原因：只查近 3 年，而该方向的老文章才是主体）
    - 多词项组时 AND → OR（第二常见：三个词全中才算命中）

    两条都是**临时**的：用户点「放宽再试」不等于他愿意改掉自己的关键词组。
    真正要改配置请走 PATCH /keyword-groups/{id}。
    """
    return SourceQuery(
        term_groups=build_term_groups(group),
        logic=_effective_logic(group, relax),
        authors=[str(a).strip() for a in (group.authors or []) if str(a).strip()],
        venues=[str(v).strip() for v in (group.venues or []) if str(v).strip()],
        # 年份清空：这是 0 条的头号原因，且放宽后仍能被评分排到后面
        year_from=None if relax else group.year_from,
        year_to=None if relax else group.year_to,
        limit=limit,
    )
