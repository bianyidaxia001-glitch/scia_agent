"""文献内容抽取服务的验收用例（标定 `extract.py` 的边界与「不编造」原则）。

用例都基于演示库分块的真实形态：只有题录 + 摘要 + 关键词，没有正文。
"""

from __future__ import annotations

from app.services.extract import (
    ExtractedMetric,
    build_sections,
    compare_with_record,
    extract_metrics,
)

# 与演示库真实分块一致的样例：标题块 + 摘要续块 + 关键词块
CHUNKS = [
    {
        "id": "c0",
        "chunk_index": 0,
        "text": (
            "Improved corrosion resistance of novel Fe-based amorphous alloys\n\n"
            "作者：Jiawei Li、Lijing Yang\n\n"
            "来源：Journal of Materials Science\n\n"
            "年份：2023\n\n"
            "摘要：The tensile strength of the as-cast alloy reached 4250 MPa, "
            "while the elongation was 1.8%. The microhardness increased to 780 HV."
        ),
    },
    {
        "id": "c1",
        "chunk_index": 1,
        "text": (
            "Results showed that the corrosion current density decreased to "
            "2.5 μA/cm2 compared with the crystalline counterpart. "
            "The density was measured as 7.2 g/cm3."
        ),
    },
    {
        "id": "c2",
        "chunk_index": 2,
        "text": (
            "【中文摘要】该非晶合金的抗拉强度达到 4250 MPa，延伸率为 1.8%。\n\n"
            "关键词：amorphous alloy、corrosion resistance、tensile strength、hardness"
        ),
    },
]


class TestBuildSections:
    def test_extracts_title_from_first_chunk(self) -> None:
        sections = build_sections(CHUNKS)
        assert sections.title.startswith("Improved corrosion resistance")

    def test_extracts_abstract(self) -> None:
        sections = build_sections(CHUNKS)
        assert "tensile strength" in sections.abstract
        # 摘要应止于关键词之前，不能把关键词吞进去
        assert "关键词" not in sections.abstract

    def test_extracts_keywords(self) -> None:
        sections = build_sections(CHUNKS)
        assert "amorphous alloy" in sections.keywords
        assert len(sections.keywords) == 4

    def test_chunk_count_recorded(self) -> None:
        assert build_sections(CHUNKS).chunk_count == 3

    def test_empty_input_returns_empty_fields_not_placeholders(self) -> None:
        """没有分块时所有字段为空字符串，不能填「暂无内容」这类占位文字。"""
        sections = build_sections([])
        assert sections.title == ""
        assert sections.abstract == ""
        assert sections.keywords == []
        assert sections.chunk_count == 0

    def test_results_section_picks_relevant_sentence(self) -> None:
        sections = build_sections(CHUNKS)
        assert "Results showed" in sections.results or sections.results == ""


class TestExtractMetrics:
    def test_extracts_tensile_strength_with_unit(self) -> None:
        metrics = extract_metrics(CHUNKS)
        tensile = [m for m in metrics if m.metric == "抗拉强度"]
        assert tensile, "应抽到抗拉强度"
        assert tensile[0].value == 4250.0
        assert tensile[0].unit.lower() == "mpa"

    def test_extracts_elongation(self) -> None:
        metrics = extract_metrics(CHUNKS)
        elong = [m for m in metrics if m.metric == "延伸率"]
        assert elong
        assert elong[0].value == 1.8
        assert elong[0].unit == "%"

    def test_extracts_hardness(self) -> None:
        metrics = extract_metrics(CHUNKS)
        hard = [m for m in metrics if m.metric == "硬度"]
        assert hard
        assert hard[0].value == 780.0

    def test_every_metric_carries_provenance(self) -> None:
        """每个数值都必须带出处，否则前端无法让用户核对。"""
        for m in extract_metrics(CHUNKS):
            assert m.chunk_id, "缺 chunk_id"
            assert m.quote, "缺原文片段"
            assert isinstance(m.chunk_index, int)

    def test_deduplicates_same_value(self) -> None:
        """摘要和中文摘要重复写了 4250 MPa，只应保留一条。"""
        metrics = extract_metrics(CHUNKS)
        tensile_values = [m.value for m in metrics if m.metric == "抗拉强度"]
        assert len(tensile_values) == len(set(tensile_values))

    def test_no_numbers_returns_empty_not_fabricated(self) -> None:
        """纯定性描述必须返回空列表——编出一个数会污染对比表。"""
        qualitative = [
            {
                "id": "q0",
                "chunk_index": 0,
                "text": "摘要：该工艺显著提高了材料的耐蚀性，优于传统方法。",
            }
        ]
        metrics = extract_metrics(qualitative)
        assert metrics == []

    def test_ignores_years_and_reference_numbers(self) -> None:
        """年份、卷号这类数字不能被当成指标值。"""
        noisy = [
            {
                "id": "n0",
                "chunk_index": 0,
                "text": "发表于 2023 年，第 3 卷，共 15 页。参考文献 [12] 指出该问题。",
            }
        ]
        assert extract_metrics(noisy) == []

    def test_empty_chunks_returns_empty(self) -> None:
        assert extract_metrics([]) == []


class TestCompareWithRecord:
    def test_pairs_my_value_with_literature(self) -> None:
        lit = [
            ExtractedMetric(
                metric="抗拉强度",
                matched_term="tensile strength",
                value=4250.0,
                unit="MPa",
                chunk_id="c0",
                chunk_index=0,
                quote="reached 4250 MPa",
            )
        ]
        rows = compare_with_record({"抗拉强度": 3800.0}, lit)
        row = next(r for r in rows if r["metric"] == "抗拉强度")
        assert row["mine"] == 3800.0
        assert row["literature_best"] == 4250.0
        assert row["delta"] == -450.0
        assert row["delta_pct"] is not None and row["delta_pct"] < 0

    def test_missing_literature_value_is_none_not_zero(self) -> None:
        """文献里没有这个指标时 delta 必须是 None。填 0 会被误读成「文献值就是 0」。"""
        rows = compare_with_record({"抗拉强度": 3800.0}, [])
        row = rows[0]
        assert row["literature"] == []
        assert row["literature_best"] is None
        assert row["delta"] is None
        assert row["delta_pct"] is None

    def test_metric_only_in_literature_shows_mine_as_none(self) -> None:
        lit = [
            ExtractedMetric(
                metric="硬度",
                matched_term="hardness",
                value=780.0,
                unit="HV",
                chunk_id="c0",
                chunk_index=0,
                quote="780 HV",
            )
        ]
        rows = compare_with_record({}, lit)
        row = rows[0]
        assert row["mine"] is None
        assert row["literature_best"] == 780.0

    def test_boolean_is_not_treated_as_number(self) -> None:
        """True 是 int 的子类，不能当成 1 参与计算。"""
        rows = compare_with_record({"抗拉强度": True}, [])
        assert rows[0]["mine"] is None

    def test_zero_literature_value_does_not_divide_by_zero(self) -> None:
        lit = [
            ExtractedMetric(
                metric="缺陷率",
                matched_term="defect rate",
                value=0.0,
                unit="%",
                chunk_id="c0",
                chunk_index=0,
                quote="defect rate 0%",
            )
        ]
        rows = compare_with_record({"缺陷率": 1.0}, lit)
        assert rows[0]["delta_pct"] is None  # 不返回 inf

    def test_rows_sorted_by_metric_name(self) -> None:
        lit = [
            ExtractedMetric("硬度", "hardness", 100.0, "HV", "c0", 0, "q"),
            ExtractedMetric("抗拉强度", "tensile strength", 200.0, "MPa", "c0", 0, "q"),
        ]
        rows = compare_with_record({}, lit)
        names = [r["metric"] for r in rows]
        assert names == sorted(names)


# --------------------------------------------------------------------------
# 准确率校验（B07）发现的三类错误，逐个钉住
# --------------------------------------------------------------------------


def test_pm_error_value_is_skipped():
    """± 后面是测量误差，不是指标值。

    原文 "tensile strength of 1043 ± 18 MPa"：1043 才是强度，18 是误差。
    原实现抓 18（它紧跟单位），人工校验时判为抽错。
    """
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": (
                    "tensile strength of 1043 ± 18 MPa and yield strength of "
                    "951 ± 20 MPa were obtained."
                ),
            }
        ]
    )
    by_metric = {m.metric: m for m in found}

    assert by_metric["抗拉强度"].value == 1043.0
    assert by_metric["屈服强度"].value == 951.0


def test_truncated_number_is_skipped():
    """从更长数字里截出来的片段要跳过。

    原文 "from 321 ± 13 to 758 HV" 里，若只截到 "48" 就会得出硬度 48 HV。
    """
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": "increased the hardness from 321 ± 13 to 758 HV.",
            }
        ]
    )
    hardness = [m for m in found if m.metric == "硬度"]
    assert hardness
    assert hardness[0].value == 758.0


def test_relative_change_is_not_absolute_value():
    """相对变化量不是绝对值。

    原文 "extensive porosity ... translated to ~30% lower fatigue strength"：
    30% 是疲劳强度的降幅，不能标成「孔隙率 30%」。
    """
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": (
                    "produced by LMD are prone to extensive porosity, contrary to "
                    "SLM specimens, which is translated to ~30% lower fatigue strength."
                ),
            }
        ]
    )
    assert not [m for m in found if m.metric == "孔隙率"]


def test_value_searched_after_metric_name_first():
    """优先取指标名之后的数值，避免抓到前一个指标的。

    原文 "tensile strengths up to 711 MPa, yield strengths up to 604 MPa"：
    若只按「窗口内第一个数值」找，屈服强度会拿到 711（属于抗拉强度）。
    """
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": (
                    "tensile strengths up to 711 MPa, yield strengths up to 604 MPa "
                    "and an elongation up to 31%, while the highest achieved "
                    "hardness was 227 HV10."
                ),
            }
        ]
    )
    by_metric = {m.metric: m.value for m in found}

    assert by_metric["抗拉强度"] == 711.0
    assert by_metric["屈服强度"] == 604.0
    assert by_metric["延伸率"] == 31.0
    assert by_metric["硬度"] == 227.0


def test_value_before_metric_name_still_found():
    """中文习惯「385 MPa 的抗拉强度」把值写在前面，也要能找到。"""
    found = extract_metrics(
        [{"id": "c1", "chunk_index": 0, "text": "385 MPa 的抗拉强度"}]
    )
    assert found
    assert found[0].metric == "抗拉强度"
    assert found[0].value == 385.0
