"""元数据抽取与去重的单元测试（FR2.1 / FR2.2）。

覆盖 BibTeX 解析、PDF 文本启发式、Crossref 官方接口（用 MockTransport 注入，
不发起真实网络请求）、链接解析与去重键归一化。
"""

from pathlib import Path

import httpx
import pytest

from app.services.metadata import (
    MetadataExtractionError,
    MetadataFetchError,
    PaperMetadata,
    build_dedup_key,
    extract_pdf_metadata,
    fetch_doi_metadata,
    normalize_doi,
    parse_bibtex,
    parse_link_metadata,
)
from app.services.metadata.dedup import normalize_tags, tag_search_pattern, tags_to_text
from app.services.metadata.pdf import analyse_pdf_text

# --------------------------------------------------------------------------------------
# BibTeX
# --------------------------------------------------------------------------------------

BIBTEX_SAMPLE = r"""
% 这是注释行，应被忽略
@article{zhang2024laser,
  title   = {激光选区熔化中扫描速度对致密度的影响},
  author  = {Zhang, San and Li, Si and 王五},
  journal = {中国激光},
  year    = {2024},
  doi     = {10.3788/CJL202451.0102001},
  keywords= {增材制造, 激光, 致密度},
  abstract= {本文研究了扫描速度与致密度的关系},
}

@inproceedings{chen2023defect,
  title     = "Porosity formation in laser powder bed fusion",
  author    = "Chen, Wei and Zhao, Liu",
  booktitle = "Proceedings of the 12th International Conference on Additive Manufacturing",
  year      = 2023,
  url       = {https://example.org/paper/123}
}
"""


def test_parse_bibtex_extracts_article_fields() -> None:
    """@article 的标题、作者、期刊、年份、DOI、关键词应被正确抽取。"""
    entries = parse_bibtex(BIBTEX_SAMPLE)

    assert len(entries) == 2
    first = entries[0]
    assert first.title == "激光选区熔化中扫描速度对致密度的影响"
    # "Last, First" 归一化为 "First Last"
    assert first.authors == ["San Zhang", "Si Li", "王五"]
    assert first.year == 2024
    assert first.venue == "中国激光"
    assert first.doi == "10.3788/cjl202451.0102001"
    assert first.keywords == ["增材制造", "激光", "致密度"]
    assert first.abstract == "本文研究了扫描速度与致密度的关系"
    assert first.confidence == 0.7


def test_parse_bibtex_supports_quoted_values_and_bare_year() -> None:
    """双引号字段值与裸值年份应被正确解析。"""
    second = parse_bibtex(BIBTEX_SAMPLE)[1]

    assert second.title == "Porosity formation in laser powder bed fusion"
    assert second.authors == ["Wei Chen", "Liu Zhao"]
    assert second.year == 2023
    assert second.venue.startswith("Proceedings of the 12th")
    assert second.url == "https://example.org/paper/123"
    assert second.doi is None


def test_parse_bibtex_handles_nested_braces() -> None:
    """字段值中的嵌套花括号不应截断内容。"""
    text = "@article{k, title={A {Study} of {LPBF}}, author={A, B}, year={2022}}"
    entry = parse_bibtex(text)[0]

    assert entry.title == "A Study of LPBF"


def test_parse_bibtex_skips_entries_without_title_and_author() -> None:
    """既无标题也无作者的条目（如 @comment）应被跳过。"""
    text = "@comment{this is just a comment}\n@article{k, year={2020}}"
    assert parse_bibtex(text) == []


def test_parse_bibtex_returns_empty_for_plain_text() -> None:
    """非 BibTeX 文本应返回空列表，而不是抛异常。"""
    assert parse_bibtex("这只是一段普通文字，没有任何条目。") == []


# --------------------------------------------------------------------------------------
# PDF 文本启发式
# --------------------------------------------------------------------------------------


def test_analyse_pdf_text_extracts_title_year_and_doi() -> None:
    """首页文本中的标题、年份与 DOI 应被抽取，置信度标记为启发式（0.5）。"""
    text = (
        "Journal of Laser Applications, Vol. 36, No. 2\n"
        "DOI: 10.2351/7.0001234\n"
        "Effect of scanning speed on densification in laser powder bed fusion\n"
        "Wei Chen, Liu Zhao\n"
        "Received 12 March 2024; accepted 20 April 2024\n"
    )

    metadata = analyse_pdf_text(text)

    assert metadata.title == "Effect of scanning speed on densification in laser powder bed fusion"
    assert metadata.doi == "10.2351/7.0001234"
    assert metadata.year == 2024
    assert metadata.confidence == 0.5


def test_analyse_pdf_text_skips_header_noise_lines() -> None:
    """页眉、版权与收稿信息不应被当成标题。"""
    text = (
        "© 2024 The Authors. All rights reserved.\n"
        "https://doi.org/10.1016/j.addma.2024.104000\n"
        "Additive Manufacturing 88 (2024) 104000\n"
        "In-situ monitoring of melt pool dynamics using high-speed imaging\n"
    )

    metadata = analyse_pdf_text(text)

    assert metadata.title == "In-situ monitoring of melt pool dynamics using high-speed imaging"


def test_analyse_pdf_text_skips_journal_footnote_block() -> None:
    """中文期刊首页脚注（收稿日期/基金项目/作者简介）排正文之前时，不能抢当标题。

    实测样本：某金融论文首页的文本流顺序是「［收稿日期］→ 2025-12-16 →
    ［基金项目］→ 国家社会科学基金重大项目 → …→ ［作者简介］→ 沈伟鹏（1998—）…」
    之后才是「金融市场一体化对企业合规发展的影响研究」。原逻辑只看前 25 行，
    于是把「国家社会科学基金重大项目」当成了标题（2026-11-22 功能测试 5.5）。
    """
    text = (
        "［\n收稿日期\n］\n2025-12-16\n［\n基金项目\n］\n国家社会科学基金重大项目\n"
        "(\n23＆ZD066\n) ;\n教育部人文社会科学研究青年基金项目\n(\n25YJC790056\n) ;\n"
        "［\n作者简介\n］\n沈伟鹏\n(\n1998\n—\n) ，\n男\n，\n广东梅州人\n，\n"
        "暨南大学产业经济研究院博士研究生\n"
        "金融市场一体化对企业合规发展的影响研究\n"
        "沈伟鹏\n1\n，\n戴艳娟\n2\n(\n1．\n暨南大学 产业经济研究院\n，\n广东 广州\n510632\n"
    )

    metadata = analyse_pdf_text(text)

    assert metadata.title == "金融市场一体化对企业合规发展的影响研究"


def test_analyse_pdf_text_rejects_abstract_sentence_from_two_column_layout() -> None:
    """双栏 PDF 按行拼接出的摘要句（约 100 字符）不能当标题。

    这些行的长度稳定在 95—115，恰好落在原先「12—300 字」的窗口里，
    于是一整句摘要被当成了题名（实测 8 篇英文 PDF 全部如此）。
    """
    text = (
        "Besides the optimisation of process parameters such as laser power or scan speed, the choice of the\n"
        "scan path represents a possibility to optimise the laser powder bed fusion process even further. The\n"
        "usual hatching strategy creates a homogeneous microstructure but makes it necessary to switch the\n"
    )

    metadata = analyse_pdf_text(text)

    assert metadata.title is None
    assert metadata.is_insufficient is True


def test_analyse_pdf_text_rejects_body_text_with_citation_markers() -> None:
    """正文里的引用句（`et al.` / `[ 8 ]` / 以虚词收尾）不能当标题。"""
    text = (
        "10 ] uses melt pool size as an input for a closed-loop control to adjust the laser power . "
        "Ocylok et al. [ 8\n"
        "For the evaluation of the structural integrity of the material, a nondestructive estimation of RS is\n"
    )

    metadata = analyse_pdf_text(text)

    assert metadata.title is None


def test_analyse_pdf_text_keeps_long_title_with_colon() -> None:
    """长英文标题（带冒号分层）不能被长度规则误杀。"""
    text = (
        "Laser Powder Bed Fusion: Process Parameters and Relative Density of 316L Stainless Steel\n"
        "Abstract. This study investigates the influence of laser power, scanning speed and hatch spacing.\n"
    )

    metadata = analyse_pdf_text(text)

    assert metadata.title == (
        "Laser Powder Bed Fusion: Process Parameters and Relative Density of 316L Stainless Steel"
    )


def test_analyse_pdf_text_returns_low_confidence_without_title() -> None:
    """无法识别标题时应给出低置信度，交由上层提示人工补全。"""
    metadata = analyse_pdf_text("123\n45\n67\n")

    assert metadata.title is None
    assert metadata.is_insufficient is True
    assert metadata.confidence <= 0.1


def test_extract_pdf_metadata_on_blank_pdf(tmp_path: Path) -> None:
    """空白 PDF 可被正常读取，但抽取不到元数据（置信度 0，需人工补全）。"""
    from pypdf import PdfWriter

    path = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with path.open("wb") as handle:
        writer.write(handle)

    metadata = extract_pdf_metadata(path)

    assert metadata.title is None
    assert metadata.confidence == 0.0


def test_extract_pdf_metadata_raises_on_non_pdf(tmp_path: Path) -> None:
    """非 PDF 文件应抛出可读的业务异常。"""
    path = tmp_path / "not-a-pdf.pdf"
    path.write_bytes(b"this is definitely not a pdf")

    with pytest.raises(MetadataExtractionError):
        extract_pdf_metadata(path)


# --------------------------------------------------------------------------------------
# Crossref（MockTransport，无真实网络请求）
# --------------------------------------------------------------------------------------

_CROSSREF_MESSAGE = {
    "title": ["Additive manufacturing of Ti-6Al-4V: a review"],
    "author": [
        {"given": "San", "family": "Zhang"},
        {"name": "IMUT Research Group"},
    ],
    "published-print": {"date-parts": [[2024, 5, 1]]},
    "container-title": ["Additive Manufacturing"],
    "abstract": "<jats:p>This review <jats:italic>covers</jats:italic> LPBF.</jats:p>",
    "subject": ["Materials Science", "Mechanical Engineering"],
    "URL": "https://doi.org/10.1016/j.addma.2024.104000",
}


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_doi_metadata_maps_crossref_fields() -> None:
    """Crossref 响应应被映射为统一元数据，JATS 标签需剥离。"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert "10.1016/j.addma.2024.104000" in str(request.url)
        return httpx.Response(200, json={"message": _CROSSREF_MESSAGE})

    metadata = fetch_doi_metadata("10.1016/J.ADDMA.2024.104000", client=_mock_client(handler))

    assert metadata.title == "Additive manufacturing of Ti-6Al-4V: a review"
    assert metadata.authors == ["San Zhang", "IMUT Research Group"]
    assert metadata.year == 2024
    assert metadata.venue == "Additive Manufacturing"
    assert metadata.doi == "10.1016/j.addma.2024.104000"
    assert metadata.abstract == "This review covers LPBF."
    assert metadata.keywords == ["Materials Science", "Mechanical Engineering"]
    assert metadata.confidence == 0.95


def test_fetch_doi_metadata_not_found() -> None:
    """Crossref 404 应映射为 not_found（可提示用户核对 DOI）。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"status": "ok"})

    with pytest.raises(MetadataFetchError) as excinfo:
        fetch_doi_metadata("10.9999/does-not-exist", client=_mock_client(handler))

    assert excinfo.value.kind == "not_found"


def test_fetch_doi_metadata_network_error() -> None:
    """网络异常应映射为 network（接口层转 5xx，可重试）。"""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(MetadataFetchError) as excinfo:
        fetch_doi_metadata("10.1016/j.addma.2024.104000", client=_mock_client(handler))

    assert excinfo.value.kind == "network"


def test_fetch_doi_metadata_rejects_invalid_doi() -> None:
    """非法 DOI 应直接判定为 invalid，不发起请求。"""
    with pytest.raises(MetadataFetchError) as excinfo:
        fetch_doi_metadata("   ")

    assert excinfo.value.kind == "invalid"


# --------------------------------------------------------------------------------------
# 链接解析（不抓取页面）
# --------------------------------------------------------------------------------------


def test_parse_link_metadata_extracts_doi_from_url() -> None:
    """doi.org 链接应提取出 DOI。"""
    metadata = parse_link_metadata("https://doi.org/10.1016/J.Addma.2024.104000")

    assert metadata.doi == "10.1016/j.addma.2024.104000"
    assert metadata.confidence == 0.4


def test_parse_link_metadata_records_arxiv_id_without_title() -> None:
    """arXiv 链接只记录编号，标题留空（合规：不抓取网页）。"""
    metadata = parse_link_metadata("https://arxiv.org/abs/2401.01234")

    assert metadata.title is None
    assert metadata.keywords == ["arXiv:2401.01234"]
    assert metadata.is_insufficient is True


def test_parse_link_metadata_rejects_non_http_url() -> None:
    """非 http(s) 链接应被拒绝。"""
    with pytest.raises(MetadataExtractionError):
        parse_link_metadata("ftp://example.org/file.pdf")


# --------------------------------------------------------------------------------------
# 去重键与标签
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10.1016/J.Addma.2024.104000", "10.1016/j.addma.2024.104000"),
        ("https://doi.org/10.1016/j.addma.2024.104000", "10.1016/j.addma.2024.104000"),
        ("doi: 10.1016/j.addma.2024.104000", "10.1016/j.addma.2024.104000"),
        ("doi：10.1016/j.addma.2024.104000", "10.1016/j.addma.2024.104000"),
        ("  10.1016/j.addma.2024.104000.  ", "10.1016/j.addma.2024.104000"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_doi(raw: str | None, expected: str | None) -> None:
    """DOI 归一化应容忍前缀、大小写、全角冒号与尾随标点。"""
    assert normalize_doi(raw) == expected


def test_build_dedup_key_prefers_doi_then_title_year() -> None:
    """有 DOI 用 DOI，无 DOI 退化为标题+年份。"""
    with_doi = build_dedup_key(doi="https://doi.org/10.1/AbC", title="Some Title", year=2024)
    assert with_doi == "doi:10.1/abc"

    without_doi = build_dedup_key(doi=None, title="Some Title!", year=2024)
    assert without_doi == "title:sometitle|2024"


def test_build_dedup_key_ignores_punctuation_and_case_in_title() -> None:
    """标题的大小写与标点差异不应造成重复漏判。"""
    first = build_dedup_key(doi=None, title="Laser Powder-Bed Fusion: A Review", year=2023)
    second = build_dedup_key(doi=None, title="laser powder bed fusion a review", year=2023)

    assert first == second


def test_normalize_tags_deduplicates_case_insensitively() -> None:
    """标签去重忽略大小写，并剔除空白项。"""
    assert normalize_tags(["激光", "激光", " LPBF ", "lpbf", ""]) == ["激光", "LPBF"]


def test_tags_to_text_and_search_pattern_round_trip() -> None:
    """标签编码应能被对应的 LIKE 模式命中。"""
    encoded = tags_to_text(["激光", "LPBF"])

    assert encoded == "|激光|lpbf|"
    assert "lpbf" in encoded
    pattern = tag_search_pattern("LPBF").strip("%").strip("|")
    assert pattern in encoded.strip("|").split("|")


def test_merge_missing_fills_only_empty_fields() -> None:
    """元数据补全不应覆盖已有值，且置信度取较高者。"""
    base = PaperMetadata(title="T", confidence=0.4)
    base.merge_missing(PaperMetadata(title="其他标题", year=2024, confidence=0.95))

    assert base.title == "T"
    assert base.year == 2024
    assert base.confidence == 0.95
