"""参考文献格式化（C-1）的用例。

这是纯函数，所以测试可以直接钉死输出字符串。重点在三点：
- 三种语言的作者名在不同格式下的形态；
- 缺字段时**省略**而不是输出 None/undefined；
- 中文"等"与西文 "et al." 的分流。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import citation_format


def _doc(**kwargs):
    base = {
        "title": "Laser powder bed fusion of Ti-6Al-4V",
        "authors": ["San Zhang", "Wei Chen"],
        "year": 2024,
        "venue": "Additive Manufacturing",
        "doi": "10.1000/xyz",
        "source_type": "doi",
        "url": None,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_html_entities_are_unescaped():
    """Crossref / S2 的 title 与 venue 常带 HTML 实体，不解码会原样进参考文献。

    注意：实体解码只处理 `&amp;` 这类，不处理 `<i>` 这类标签 —— 去标签会误伤
    数学表达式（如 `x<y`），故本用例只钉实体边界。
    """
    doc = _doc(title="Materials &amp; Design", venue="J. &lt;Test&gt;")
    text = citation_format.format_references([doc], "gbt7714")
    assert "&amp;" not in text
    assert "&lt;" not in text
    assert "Materials & Design" in text


def test_gbt7714_basic():
    text = citation_format.format_references([_doc()], "gbt7714")
    assert text.startswith("[1] ")
    assert "San Zhang" in text
    assert "[J]" in text
    assert "Additive Manufacturing" in text
    assert "2024" in text
    assert "DOI: 10.1000/xyz" in text


def test_gbt7714_chinese_authors_use_deng():
    """中文作者超过三人时用「等」。"""
    doc = _doc(authors=["张三", "李四", "王五", "赵六"])
    text = citation_format.format_references([doc], "gbt7714")
    assert "等" in text
    assert "赵六" not in text  # 第 4 位被截断


def test_gbt7714_western_authors_use_et_al():
    doc = _doc(authors=["A One", "B Two", "C Three", "D Four"])
    text = citation_format.format_references([doc], "gbt7714")
    assert "et al." in text
    assert "D Four" not in text


def test_gbt7714_western_et_al_has_no_double_period():
    """`et al.` 自带句点，不能再补一个。

    上面的用例只断言 `"et al." in text`，`"et al.."` 也能通过，
    于是这个 bug 一直藏到参考文献章真正渲染出来才被发现。
    """
    doc = _doc(authors=["A One", "B Two", "C Three", "D Four"])
    text = citation_format.format_references([doc], "gbt7714")
    assert "et al.." not in text
    assert "et al. " in text


def test_gbt7714_chinese_deng_keeps_period():
    """「等」后面必须仍有句号 —— 修双句号时不能把中文路径一起改坏。"""
    doc = _doc(authors=["张三", "李四", "王五", "赵六"])
    text = citation_format.format_references([doc], "gbt7714")
    assert "等. " in text


def test_missing_fields_do_not_leak_placeholders():
    """缺 DOI / 年份 / 期刊时不能出现 None、undefined、null。"""
    doc = _doc(year=None, venue=None, doi=None)
    for style in ("gbt7714", "apa", "ieee", "bibtex"):
        text = citation_format.format_references([doc], style)
        lowered = text.lower()
        assert "none" not in lowered
        assert "undefined" not in lowered
        assert "null" not in lowered


def test_apa_name_conversion():
    text = citation_format.format_references([_doc()], "apa")
    # San Zhang → Zhang, S.
    assert "Zhang, S." in text
    assert "(2024)" in text
    assert "https://doi.org/10.1000/xyz" in text


def test_apa_sorted_by_author():
    docs = [
        _doc(title="Zeta paper", authors=["Zed Zulu"]),
        _doc(title="Alpha paper", authors=["Amy Adams"]),
    ]
    text = citation_format.format_references(docs, "apa")
    assert text.index("Adams") < text.index("Zulu")


def test_ieee_format():
    text = citation_format.format_references([_doc()], "ieee")
    assert text.startswith("[1] S. Zhang")
    assert '"Laser powder bed fusion of Ti-6Al-4V,"' in text


def test_bibtex_structure():
    text = citation_format.format_references([_doc()], "bibtex")
    assert text.startswith("@article{")
    assert "title = {Laser powder bed fusion of Ti-6Al-4V}" in text
    assert "author = {San Zhang and Wei Chen}" in text
    assert "journal = {Additive Manufacturing}" in text
    assert "year = {2024}" in text
    assert "doi = {10.1000/xyz}" in text


def test_bibtex_key_shape():
    text = citation_format.format_references([_doc()], "bibtex")
    # zhang + 2024 + laser
    assert "@article{zhang2024laser," in text


def test_empty_author_list_falls_back_gracefully():
    doc = _doc(authors=[])
    for style in ("gbt7714", "apa", "ieee", "bibtex"):
        text = citation_format.format_references([doc], style)
        assert text.strip() != ""


def test_multiple_documents_numbering():
    docs = [_doc(title="First"), _doc(title="Second")]
    gbt = citation_format.format_references(docs, "gbt7714").splitlines()
    assert gbt[0].startswith("[1] ")
    assert gbt[1].startswith("[2] ")

    ieee = citation_format.format_references(docs, "ieee").splitlines()
    assert ieee[0].startswith("[1] ")
    assert ieee[1].startswith("[2] ")


def test_unsupported_style_raises():
    """A2 之前这里拿 `mla` 当「不支持的样式」的例子 —— 现在 MLA 已实现，
    换成真正不存在的名字。这样测试的意图（未知样式要报错）不变，
    而不会因为「功能变多了」而误红。"""
    with pytest.raises(ValueError):
        citation_format.format_references([_doc()], "harvard")  # type: ignore[arg-type]


def test_empty_document_list():
    assert citation_format.format_references([], "gbt7714") == ""
    assert citation_format.format_references([], "bibtex") == ""


def test_bibtex_keys_are_unique():
    """同作者 + 同年 + 标题首词相同的文献必须拿到不同 key。

    BibTeX 对重复 key 报 "Repeated entry" 并只保留一条，
    导出的 .bib 在 EndNote/Zotero 里会静默丢文献——比报错更糟。
    """
    import re

    docs = [
        _doc(title="Laser cladding of steel"),
        _doc(title="Laser welding of titanium"),
        _doc(title="Laser"),
    ]
    out = citation_format.format_references(docs, "bibtex")
    keys = re.findall(r"@article\{([^,]+),", out)

    assert len(keys) == 3
    assert len(set(keys)) == 3, f"key 重复：{keys}"
    # 冲突时应带后缀而不是重新编号
    assert keys[0] == "zhang2024laser"
    assert keys[1] == "zhang2024lasera"
