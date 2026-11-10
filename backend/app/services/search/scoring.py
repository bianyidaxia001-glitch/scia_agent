"""可解释的相关性评分（FR1.1 / FR1.4）。

设计原则：先用**确定性的规则打分**（关键词命中覆盖率），保证评分完全可解释、可复核；
后续接入 LLM 语义评分时，本规则分可作为基线对照（FR4.3 的 A/B 对照也需要该基线）。

权重：标题命中记 1.0，摘要/刊名命中记 0.5；得分 = 各组最佳命中加权和 / 词项组数。
"""

TITLE_WEIGHT = 1.0
OTHER_WEIGHT = 0.5


def score_record(
    *,
    title: str,
    abstract: str | None,
    venue: str | None,
    term_groups: list[list[str]],
) -> tuple[float, str]:
    """返回 (相关性得分 0—1, 命中说明)。"""
    if not term_groups:
        return 0.0, "未配置关键词"

    title_lower = (title or "").lower()
    other_lower = f"{abstract or ''} {venue or ''}".lower()

    total = 0.0
    reasons: list[str] = []
    for group in term_groups:
        matched_in_title = next((term for term in group if term.lower() in title_lower), None)
        if matched_in_title is not None:
            total += TITLE_WEIGHT
            reasons.append(f"标题命中「{matched_in_title}」")
            continue
        matched_other = next((term for term in group if term.lower() in other_lower), None)
        if matched_other is not None:
            total += OTHER_WEIGHT
            reasons.append(f"摘要/刊名命中「{matched_other}」")

    score = round(total / len(term_groups), 4)
    return score, ("；".join(reasons)[:500] if reasons else "未命中任何关键词")
