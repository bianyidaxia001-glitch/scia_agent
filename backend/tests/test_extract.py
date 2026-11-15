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


def test_porosity_does_not_steal_relative_density_value():
    """孔隙率与相对密度是互补量，占用的数值不能互相挪用。

    实测原文（演示库第二块的真实开头，分块边界正好切在 relative den|sity）：
    "sity above 99.5 percent. Lack-of-fusion porosity dominates at energy density
    below 45 J/mm3, whereas keyhole mode porosity appears above 90 J/mm3. ..."

    抽「孔隙率」时，porosity 之后只有 45/90 J/mm3（单位不是 %），
    原实现回退到指标名之前，抓到 99.5 percent，于是
    「相对密度 99.5%」被记成「孔隙率 99.5%」，对比表算出 delta=-98.7。
    """
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": (
                    "sity above 99.5 percent. Lack-of-fusion porosity dominates at "
                    "energy density below 45 J/mm3, whereas keyhole mode porosity "
                    "appears above 90 J/mm3. A laser power of 200 W combined with a "
                    "scanning speed of 800 mm/s produced the highest relative density "
                    "of 99.7 percent in this experimental window."
                ),
            }
        ]
    )
    by_metric = {m.metric: m.value for m in found}

    # 核心断言：孔隙率绝不能是 99.5（那是相对密度的值）
    assert by_metric.get("孔隙率") != 99.5
    assert "孔隙率" not in by_metric
    # 相对密度取自己的 99.7
    assert by_metric["相对密度"] == 99.7


def test_complementary_metrics_in_same_sentence_each_takes_own_value():
    """同一句里两个互补指标并现时，各自取各自的值，不能一刀切误杀。

    这条防止上面的修复矫枉过正：如果规则写成「窗口里出现互补词就丢弃」，
    这里 porosity 的 0.3 会被 relative density 的存在误杀。
    """
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": (
                    "The specimens showed a relative density of 99.7 percent "
                    "and a porosity of 0.3 percent."
                ),
            }
        ]
    )
    by_metric = {m.metric: m.value for m in found}

    assert by_metric["相对密度"] == 99.7
    assert by_metric["孔隙率"] == 0.3


def test_porosity_still_works_when_value_after_name():
    """禁用回退不能把正常的「指标名 + 数值」也弄丢。"""
    found = extract_metrics(
        [{"id": "c1", "chunk_index": 0, "text": "The measured porosity was 0.5% for all samples."}]
    )
    by_metric = {m.metric: m.value for m in found}
    assert by_metric["孔隙率"] == 0.5


def test_chinese_complementary_metrics_not_confused():
    """中文表述同样要分清「致密度」和「孔隙率」。"""
    found = extract_metrics(
        [{"id": "c1", "chunk_index": 0, "text": "试样致密度为 99.2%，孔隙率 0.8%，抗拉强度 420 MPa。"}]
    )
    by_metric = {m.metric: m.value for m in found}
    assert by_metric["相对密度"] == 99.2
    assert by_metric["孔隙率"] == 0.8


# ============================================================
# DG-02：把「有数值却抽不出来」的几类真实写法补上
# ============================================================


def test_value_after_later_occurrence_of_metric_name():
    """指标词第一次出现处没数值时，要继续往后找，不能就此放弃。

    实测原文：
    "the tensile strength and Vickers hardness of the SLM specimens also
     increased, with the tensile strength reaching maximum values of 640 MPa"
    第一次出现的 tensile strength 后面紧跟的是另一个指标，真正的 640 MPa 在第二次。
    """
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": (
                    "the tensile strength and Vickers hardness of the SLM specimens "
                    "also increased, with the tensile strength reaching maximum "
                    "values of 640 MPa"
                ),
            }
        ]
    )
    by_metric = {m.metric: m.value for m in found}
    assert by_metric["抗拉强度"] == 640.0


def test_value_before_metric_name_when_adjacent():
    """英文摘要常写「99.2 percent relative density」，值在指标名之前且紧邻。

    互补指标原先一律禁止前置查找，这类句子整句丢数。
    现在只放开「数值与指标名之间几乎没别的词」的情况。
    """
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": (
                    "A volumetric energy density of 55 J per cubic millimetre "
                    "produced samples with 99.2 percent relative density."
                ),
            }
        ]
    )
    by_metric = {m.metric: m.value for m in found}
    assert by_metric["相对密度"] == 99.2
    assert by_metric["能量密度"] == 55.0


def test_adjacent_rule_does_not_reopen_the_stealing_hole():
    """放开紧邻前置后，孔隙率仍不能偷走上一句 relative density 的 99.5。

    间隔是 "99.5 percent. Lack-of-fusion " —— 远超紧邻阈值，必须仍被拦住。
    """
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": (
                    "sity above 99.5 percent. Lack-of-fusion porosity dominates at "
                    "energy density below 45 J/mm3, whereas keyhole mode porosity "
                    "appears above 90 J/mm3."
                ),
            }
        ]
    )
    by_metric = {m.metric: m.value for m in found}
    assert "孔隙率" not in by_metric
    assert by_metric["能量密度"] == 45.0


def test_spelled_out_units_are_recognised():
    """单位写成完整单词也要认：mm per second / J per cubic millimetre。"""
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": (
                    "Higher scan speeds above 1200 mm per second led to increased "
                    "porosity. A volumetric energy density of 55 J per cubic "
                    "millimetre produced fully dense samples."
                ),
            }
        ]
    )
    by_metric = {m.metric: m.value for m in found}
    assert by_metric["扫描速度"] == 1200.0
    assert by_metric["能量密度"] == 55.0


def test_unit_spacing_variants_share_one_display_unit():
    """J/mm3、J/mm 3、J per cubic millimetre 是同一个单位，展示要统一。

    不统一的话对比表里会出现「55 j/mm3」和「55 J/mm3」两个看起来不同的单位。
    """
    found = extract_metrics(
        [
            {"id": "c1", "chunk_index": 0, "text": "energy density of 27 J/mm 3"},
            {"id": "c2", "chunk_index": 0, "text": "energy density of 55 J/mm3"},
        ]
    )
    units = {m.unit for m in found if m.metric == "能量密度"}
    assert units == {"J/mm3"}


def test_typeset_minus_sign_is_negative_value():
    """排版负号（U+2212）也要能转成负数——压应力在论文里写成 "maximum =−596 MPa"。"""
    found = extract_metrics(
        [{"id": "c1", "chunk_index": 0, "text": "residual stress state (maximum =−596 MPa)"}]
    )
    assert found[0].metric == "残余应力"
    assert found[0].value == -596.0


def test_new_metrics_cover_lpbf_corpus():
    """DG-02 新加 6 个指标：能量密度 / 残余应力 / 疲劳强度 / 晶粒尺寸 / 抗压强度 / 电导率。"""
    cases = {
        "residual stresses up to 400 MPa were found": ("残余应力", 400.0),
        "a fatigue strength of 320 MPa": ("疲劳强度", 320.0),
        "the grain size was 12 μm": ("晶粒尺寸", 12.0),
        "compressive strength reached 850 MPa": ("抗压强度", 850.0),
        "electrical conductivity of 91% IACS": ("电导率", 91.0),
    }
    for text, (metric, value) in cases.items():
        found = extract_metrics([{"id": "c1", "chunk_index": 0, "text": text}])
        by_metric = {m.metric: m.value for m in found}
        assert by_metric.get(metric) == value, f"{text!r} 没抽到 {metric}={value}"


def test_thermal_conductivity_is_not_electrical_conductivity():
    """热导率与电导率是两个量，词表只收 electrical conductivity，不能误吃。

    若收裸 conductivity，"thermal conductivity of 20 W/mK" 会被记成电导率。
    """
    found = extract_metrics(
        [{"id": "c1", "chunk_index": 0, "text": "thermal conductivity of 20 W/mK"}]
    )
    assert all(m.metric != "电导率" for m in found)


def test_second_value_in_same_sentence_is_not_taken():
    """一个出现位置只取**一个**值，这是刻意的取舍，不是漏抽。

    "tensile strength reaching maximum values of 640 MPa and 777 MPa" 里两个数都合法，
    但同一个窗口里也可能出现别的指标的数值：
    "tensile strength of 1043 MPa and yield strength of 951 MPa" 中，
    951 属于屈服强度。若把一个窗口里的数值全收，抗拉强度就会把 951 也记成自己的。
    对比表按「文献最高值」取值，取第一个通常已经够用，
    而错记一个别的指标的数会直接毁掉对比结果——所以宁可少收。
    """
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": "tensile strength reaching maximum values of 640 MPa and 777 MPa",
            }
        ]
    )
    values = [m.value for m in found if m.metric == "抗拉强度"]
    assert values == [640.0]


def test_second_metric_in_same_sentence_keeps_its_own_value():
    """紧跟着的另一个指标要拿到自己的数值，不能因为前一个指标取了值就漏掉。"""
    found = extract_metrics(
        [
            {
                "id": "c1",
                "chunk_index": 0,
                "text": "tensile strength of 1043 MPa and yield strength of 951 MPa",
            }
        ]
    )
    by_metric = {m.metric: m.value for m in found}
    assert by_metric["抗拉强度"] == 1043.0
    assert by_metric["屈服强度"] == 951.0


def test_per_chunk_value_cap_prevents_flood():
    """防御性上限：单块里同一指标最多取 2 条，防止整块都是同一指标时刷出几十条。"""
    text = " ".join(f"porosity was {v}%" for v in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6))
    found = extract_metrics([{"id": "c1", "chunk_index": 0, "text": text}])
    assert len([m for m in found if m.metric == "孔隙率"]) == 2
