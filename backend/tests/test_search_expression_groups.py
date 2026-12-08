"""检索式条件组（B7-6）。

## 这组用例守的核心

**`(A AND B) OR (C AND D)` 与 `A AND B OR C AND D` 是两回事。**
前者是「两组各满足其一」，后者按从左到右读会被理解成 `A AND (B OR C) AND D`。
两层结构存在的唯一理由就是把这件事说清楚。

## 三层防护都要有

1. **解析**：组内逻辑、组间逻辑各自生效；
2. **后置过滤**：结果必须真的按两层判（源 API 没有括号，过滤是唯一保证）；
3. **注入面**：组内校验必须复用单层 `parse` —— 抄一份出来改一边忘一边，
   会出现「单层拒绝、两层放行」的缺口，而**不会有任何测试报警**。
"""

from __future__ import annotations

import pytest

from app.core.errors import ApiError
from app.services.search import expression
from app.services.sources.base import SourceRecord


def _record(title: str, abstract: str | None = None, year: int | None = 2020) -> SourceRecord:
    return SourceRecord(
        external_id=title,
        title=title,
        abstract=abstract,
        year=year,
        venue="Additive Manufacturing",
    )


def _cond(field: str, op: str, value: str) -> dict:
    return {"field": field, "op": op, "value": value}


# ---------------------------------------------------------------------------
# 一、解析
# ---------------------------------------------------------------------------


def test_two_layers_parse_inner_and_outer_joiners():
    """组内 AND、组间 OR 各自生效。"""
    result = expression.parse(
        groups=[
            {"conditions": [_cond("title", "contains", "选区熔化"), _cond("year", "gt", "2020")]},
            {"conditions": [_cond("abstract", "contains", "孔隙")]},
        ],
        joiner="OR",
    )

    assert result.joiner == "OR", "组间应是 OR"
    assert [group.joiner for group in result.groups] == ["AND", "AND"], "组内默认 AND"
    assert len(result.groups) == 2


def test_inner_or_is_preserved():
    """组内明确写了 OR 时要保留，不能被外层覆盖。"""
    result = expression.parse(
        groups=[
            {
                "conditions": [_cond("title", "contains", "选区"), _cond("title", "contains", "熔化")],
                "joiner": "OR",
            },
            {"conditions": [_cond("abstract", "contains", "孔隙")]},
        ],
        joiner="AND",
    )

    assert result.groups[0].joiner == "OR"
    assert result.joiner == "AND"


def test_describe_shows_parentheses():
    """`describe` 要给每组加括号 —— 不加的话读不出分组。"""
    result = expression.parse(
        groups=[
            {"conditions": [_cond("title", "contains", "选区熔化")]},
            {"conditions": [_cond("abstract", "contains", "孔隙")]},
        ],
        joiner="OR",
    )
    text = result.describe()
    assert "(标题 含" in text and ") OR (" in text


def test_flat_conditions_are_filled_for_consumers_that_only_need_the_set():
    """两层时 `conditions` 仍填成扁平去重结果。

    年份区间、词项打分、零结果建议这些只关心「用了哪些条件」的地方继续读它，
    不必各自判断是哪一层。
    """
    result = expression.parse(
        groups=[
            {"conditions": [_cond("title", "contains", "A"), _cond("year", "gt", "2020")]},
            # 与第一组重复的年份条件：扁平后应只出现一次
            {"conditions": [_cond("abstract", "contains", "B"), _cond("year", "gt", "2020")]},
        ],
        joiner="OR",
    )

    assert len(result.conditions) == 3, f"应去重成 3 条，实际 {len(result.conditions)}"
    assert len(result.groups) == 2, "但组结构必须保留两份"


def test_single_layer_still_works_after_refactor():
    """单层路径完全不变（回归）。"""
    result = expression.parse(
        [_cond("title", "contains", "选区熔化"), _cond("year", "gt", "2020")], "AND"
    )
    assert result.groups == (), "单层不应产生组"
    assert result.joiner == "AND"
    assert len(result.conditions) == 2
    # effective_groups 要把它当成「只有一组」
    assert len(result.effective_groups()) == 1


# ---------------------------------------------------------------------------
# 二、校验与注入面
# ---------------------------------------------------------------------------


def test_empty_group_is_rejected():
    """空组要明确报错，不能跳过。

    跳过会让用户看到「填了 3 组」而实际只查了 2 组 —— 而从结果里看不出来。
    """
    with pytest.raises(ApiError) as excinfo:
        expression.parse(
            groups=[
                {"conditions": []},
                {"conditions": [_cond("title", "contains", "A")]},
            ]
        )
    assert excinfo.value.status_code == 422
    assert "第 1 组" in excinfo.value.message


def test_too_many_groups_is_rejected():
    with pytest.raises(ApiError) as excinfo:
        expression.parse(
            groups=[
                {"conditions": [_cond("title", "contains", f"K{index}")]}
                for index in range(expression.MAX_GROUPS + 1)
            ]
        )
    assert excinfo.value.status_code == 422
    assert "组" in excinfo.value.message


def test_total_condition_count_is_capped():
    """所有组加起来仍受总条件数上限约束。

    只管组数不管总数的话，4 组 × 6 条 = 24 个条件能绕开单层的 6 条上限，
    而「条件越多命中越少」这条判断对两层同样成立。
    """
    per_group = expression.MAX_CONDITIONS // 2 + 1
    groups = [
        {"conditions": [_cond("title", "contains", f"K{i}-{j}") for j in range(per_group)]}
        for i in range(3)
    ]
    with pytest.raises(ApiError) as excinfo:
        expression.parse(groups=groups)
    assert excinfo.value.status_code == 422
    assert "最多" in excinfo.value.message


def test_group_conditions_reuse_single_layer_validation():
    """组内校验复用单层 `parse` —— 非法字段在组里同样被拒。

    ## 为什么这条是安全用例

    注入面靠的是「字段与操作符是枚举白名单」。如果组内校验另写一份、
    漏了某个判据，就出现「单层拒绝、两层放行」的缺口 ——
    而这种不一致不会有任何其他测试报警。
    """
    with pytest.raises(ApiError) as excinfo:
        expression.parse(
            groups=[
                {
                    "conditions": [_cond("title; DROP TABLE", "contains", "x")],
                }
            ]
        )
    assert excinfo.value.status_code == 422


def test_unknown_operator_in_group_is_rejected():
    with pytest.raises(ApiError) as excinfo:
        expression.parse(groups=[{"conditions": [_cond("title", "regex", ".*")]}])
    assert excinfo.value.status_code == 422


def test_control_chars_in_group_value_are_rejected():
    with pytest.raises(ApiError) as excinfo:
        expression.parse(groups=[{"conditions": [_cond("title", "contains", "a\x00b")]}])
    assert excinfo.value.status_code == 422


# ---------------------------------------------------------------------------
# 三、后置过滤（正确性的唯一保证）
# ---------------------------------------------------------------------------


def test_filter_applies_group_semantics_not_flat_semantics():
    """`(A AND B) OR C` 必须按组判，不能压平成 `A AND B OR C`。

    造一条「满足 C 但不满足 A」的记录：按组判应保留；
    压平成「A AND (B OR C)」会误丢它 —— 而用户看到的只是「少了一条」。
    """
    condition_set = expression.parse(
        groups=[
            {
                "conditions": [
                    _cond("title", "contains", "选区熔化"),
                    _cond("year", "gt", "2020"),
                ]
            },
            {"conditions": [_cond("abstract", "contains", "孔隙")]},
        ],
        joiner="OR",
    )

    records = [
        _record("选区熔化工艺", "缺陷分析", 2023),  # 第一组满足
        _record("其他标题", "孔隙率研究", 2018),  # 只有第二组满足（年份不在第一组区间）
        _record("其他标题", "疲劳寿命", 2019),  # 都不满足
    ]

    kept, dropped = expression.filter_records(records, condition_set)
    assert [item.title for item in kept] == ["选区熔化工艺", "其他标题"]
    assert dropped == 1


def test_filter_with_outer_and_requires_every_group():
    """组间 AND：每组都要满足。"""
    condition_set = expression.parse(
        groups=[
            {"conditions": [_cond("title", "contains", "选区")]},
            {"conditions": [_cond("abstract", "contains", "孔隙")]},
        ],
        joiner="AND",
    )

    records = [
        _record("选区熔化", "孔隙研究"),  # 两组都满足
        _record("选区熔化", "疲劳研究"),  # 只满足第一组
        _record("激光熔覆", "孔隙研究"),  # 只满足第二组
    ]

    kept, dropped = expression.filter_records(records, condition_set)
    assert [item.title for item in kept] == ["选区熔化"]
    assert dropped == 2


def test_filter_with_inner_or_and_outer_and():
    """`(A OR B) AND C`：组内任一 + 另一组也必须满足。"""
    condition_set = expression.parse(
        groups=[
            {
                "conditions": [
                    _cond("title", "contains", "选区"),
                    _cond("title", "contains", "熔化"),
                ],
                "joiner": "OR",
            },
            {"conditions": [_cond("abstract", "contains", "孔隙")]},
        ],
        joiner="AND",
    )

    records = [
        _record("选区激光", "孔隙率 5%"),  # 组内第一个 + 第二组 → 保留
        _record("激光熔化", "孔隙率 3%"),  # 组内第二个 + 第二组 → 保留
        _record("选区激光", "疲劳寿命"),  # 第二组不满足 → 丢
        _record("电弧增材", "孔隙率 2%"),  # 组内都不满足 → 丢
    ]

    kept, _dropped = expression.filter_records(records, condition_set)
    assert [item.title for item in kept] == ["选区激光", "激光熔化"]


# ---------------------------------------------------------------------------
# 四、源查询逻辑（只能放宽不能收紧）
# ---------------------------------------------------------------------------


def test_source_logic_widens_when_groups_are_mixed():
    """组间 OR 时源查询用 OR。

    用 AND 传会**漏召回**，而漏掉的记录后置过滤再也救不回来
    （它只能筛已有结果，不能补）。
    """
    condition_set = expression.parse(
        groups=[
            {"conditions": [_cond("title", "contains", "选区熔化")]},
            {"conditions": [_cond("abstract", "contains", "孔隙")]},
        ],
        joiner="OR",
    )
    query = expression.to_source_query(condition_set, limit=20)
    assert query.logic == "OR"
    assert len(query.term_groups) == 2


def test_source_logic_stays_and_when_all_layers_are_and():
    """组内全 AND + 组间 AND 时用 AND —— 与单层的 AND 等价，能少拉无关记录。"""
    condition_set = expression.parse(
        groups=[
            {"conditions": [_cond("title", "contains", "选区熔化")]},
            {"conditions": [_cond("abstract", "contains", "孔隙")]},
        ],
        joiner="AND",
    )
    assert expression.to_source_query(condition_set, limit=20).logic == "AND"


def test_source_logic_widens_when_inner_or_present():
    """只要有一组内部是 OR，源查询就必须用 OR。

    `(A OR B) AND C` 用 AND 传会漏掉「只有 A 没有 B」的记录。
    """
    condition_set = expression.parse(
        groups=[
            {
                "conditions": [
                    _cond("title", "contains", "选区"),
                    _cond("title", "contains", "熔化"),
                ],
                "joiner": "OR",
            },
            {"conditions": [_cond("abstract", "contains", "孔隙")]},
        ],
        joiner="AND",
    )
    assert expression.to_source_query(condition_set, limit=20).logic == "OR"


def test_year_bounds_reads_all_groups():
    """年份区间要从**所有**组里取 —— 只看第一组会漏掉别的组里的年份条件。"""
    condition_set = expression.parse(
        groups=[
            {"conditions": [_cond("title", "contains", "A")]},
            {
                "conditions": [
                    _cond("year", "gte", "2018"),
                    _cond("year", "lte", "2024"),
                ]
            },
        ],
        joiner="OR",
    )
    assert expression.year_bounds(condition_set) == (2018, 2024)
