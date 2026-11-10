"""查询构造与相关性评分的单元测试（FR1.1）。"""

from app.models.search import BooleanLogic
from app.services.search import query_builder, scoring
from app.services.sources import arxiv, crossref, pubmed, semantic_scholar


class _FakeGroup:
    """构造关键词组的最小替身（避免依赖数据库）。"""

    def __init__(self, **kwargs) -> None:
        self.keywords = kwargs.get("keywords", [])
        self.synonyms = kwargs.get("synonyms", [])
        self.boolean_logic = kwargs.get("boolean_logic", BooleanLogic.and_.value)
        self.authors = kwargs.get("authors", [])
        self.venues = kwargs.get("venues", [])
        self.year_from = kwargs.get("year_from")
        self.year_to = kwargs.get("year_to")


def test_build_term_groups_expands_keywords_and_synonyms() -> None:
    """关键词各成一组，同义词组内部合并为一组。"""
    group = _FakeGroup(
        keywords=["激光", "增材制造"],
        synonyms=[["LPBF", "laser powder bed fusion"]],
    )

    groups = query_builder.build_term_groups(group)

    assert groups == [["激光"], ["增材制造"], ["LPBF", "laser powder bed fusion"]]


def test_build_term_groups_ignores_blank_items() -> None:
    """空白项与空同义词组被丢弃。"""
    group = _FakeGroup(keywords=["  ", "激光"], synonyms=[[], ["  "]])

    assert query_builder.build_term_groups(group) == [["激光"]]


def test_describe_query_uses_boolean_logic() -> None:
    """规范化查询表达式应体现布尔逻辑与同义词 OR。"""
    and_group = _FakeGroup(keywords=["激光", "缺陷"], synonyms=[["LPBF", "PBF"]])
    or_group = _FakeGroup(keywords=["激光", "缺陷"], boolean_logic=BooleanLogic.or_.value)

    assert query_builder.describe_query(and_group) == "(激光) AND (缺陷) AND (LPBF OR PBF)"
    assert query_builder.describe_query(or_group) == "(激光) OR (缺陷)"


def test_crossref_query_text_and_applied_capabilities() -> None:
    """Crossref：不支持布尔语法，关键词空格拼接，作者/刊名/年份以参数形式生效。"""
    group = _FakeGroup(
        keywords=["激光", "缺陷"],
        synonyms=[["LPBF", "laser powder bed fusion"]],
        authors=["Zhang San"],
        venues=["Additive Manufacturing"],
        year_from=2020,
        year_to=2024,
    )
    query = query_builder.build_source_query(group, limit=10)

    text = crossref.format_query(query)

    assert text.startswith("激光 缺陷 LPBF laser powder bed fusion")
    assert "authors=Zhang San" in text
    assert "venues=Additive Manufacturing" in text
    assert "years=2020-2024" in text
    assert crossref.META.capabilities.booleans is False
    assert crossref.META.capabilities.venues is True


def test_arxiv_query_supports_booleans_authors_and_date_range() -> None:
    """arXiv：AND/OR 与 au: 字段限定、submittedDate 范围。"""
    group = _FakeGroup(
        keywords=["激光"],
        synonyms=[["LPBF", "PBF"]],
        authors=["San Zhang"],
        year_from=2020,
        year_to=2024,
    )
    query = query_builder.build_source_query(group, limit=5)

    text = arxiv.format_query(query)

    assert '(all:"激光" AND (all:"LPBF" OR all:"PBF"))' in text
    assert 'au:"San Zhang"' in text
    assert "submittedDate:[202001010000 TO 202412312359]" in text
    # arXiv 不支持刊名过滤，能力矩阵如实标注
    assert arxiv.META.capabilities.venues is False


def test_pubmed_query_uses_field_tags() -> None:
    """PubMed：Title/Abstract、Author、Journal、Date - Publication 限定。"""
    group = _FakeGroup(
        keywords=["laser", "porosity"],
        authors=["Zhang S"],
        venues=["Additive Manufacturing"],
        year_from=2021,
        year_to=2023,
    )
    query = query_builder.build_source_query(group, limit=5)

    text = pubmed.format_query(query)

    assert '("laser"[Title/Abstract]) AND ("porosity"[Title/Abstract])' in text
    assert '"Zhang S"[Author]' in text
    assert '"Additive Manufacturing"[Journal]' in text
    assert '"2021"[Date - Publication] : "2023"[Date - Publication]' in text


def test_semantic_scholar_query_is_free_text() -> None:
    """Semantic Scholar：自由文本 + 年份区间；布尔条件不生效（如实标注）。"""
    group = _FakeGroup(keywords=["激光", "缺陷"], synonyms=[["LPBF", "PBF"]], year_from=2020)
    query = query_builder.build_source_query(group, limit=5)

    text = semantic_scholar.format_query(query)

    assert text.startswith("激光 缺陷 LPBF PBF")
    assert "years=2020-" in text
    assert semantic_scholar.META.capabilities.booleans is False


def test_score_record_title_hit_scores_full_marks() -> None:
    """标题命中记满分 1.0。"""
    score, reason = scoring.score_record(
        title="激光增材制造缺陷研究", abstract=None, venue=None, term_groups=[["激光"]]
    )

    assert score == 1.0
    assert reason == "标题命中「激光」"


def test_score_record_abstract_only_hit_scores_half() -> None:
    """仅在摘要中命中记 0.5。"""
    score, reason = scoring.score_record(
        title="Unrelated title", abstract="本文研究激光成型", venue=None, term_groups=[["激光"]]
    )

    assert score == 0.5
    assert reason == "摘要/刊名命中「激光」"


def test_score_record_venue_counts_as_secondary_match() -> None:
    """刊名命中与摘要同级（次要命中）。"""
    score, reason = scoring.score_record(
        title="Unrelated", abstract=None, venue="激光与光电子学进展", term_groups=[["激光"]]
    )

    assert score == 0.5
    assert "刊名命中" in reason


def test_score_record_combines_title_and_abstract_hits() -> None:
    """多词项组分别命中标题与摘要时按加权平均得分。"""
    score, reason = scoring.score_record(
        title="激光选区熔化工艺研究",
        abstract="讨论了球化与孔隙缺陷",
        venue=None,
        term_groups=[["激光"], ["孔隙"]],
    )

    assert score == 0.75
    assert "标题命中「激光」" in reason
    assert "摘要/刊名命中「孔隙」" in reason


def test_score_record_reports_miss() -> None:
    """完全未命中时得分 0，并给出明确说明（不伪装成高相关）。"""
    score, reason = scoring.score_record(
        title="无关标题", abstract=None, venue=None, term_groups=[["激光"]]
    )

    assert score == 0.0
    assert reason == "未命中任何关键词"


def test_score_record_without_terms_returns_zero() -> None:
    """未配置关键词时不给出任何得分。"""
    assert scoring.score_record(title="任意", abstract=None, venue=None, term_groups=[]) == (
        0.0,
        "未配置关键词",
    )
