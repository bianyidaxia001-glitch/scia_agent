"""Crossref 摘要清理（`clean_abstract`）的形态覆盖。

## 为什么单独一个文件

`clean_abstract` 被 `sources/crossref.py` 与 `metadata/crossref.py` 共用，
是「上游文本 → 库里纯文本」的唯一闸门。它的输入形态比看起来多，
每漏一种就会在界面上留下可见脏数据 —— 这次的例子是 `/briefs` 详情里
直接显示 `&lt;div class="section abstract"&gt;` 给用户看。

## 四种输入形态（2026-12-07 按真实抓取结果整理）

| 形态 | 来源 | 期望 |
|---|---|---|
| 真 JATS XML | 多数期刊 | 剥标签留正文 |
| **被转义的 HTML 字符串** | MDPI / Springer 把 HTML 存成字符串 | 先还原再剥 |
| 纯文本 | 部分期刊 | 原样 |
| 纯文本内含实体 | 作者写了 `&` | 还原成 `&` |
"""

import pytest

from app.services.metadata.crossref import clean_abstract


def test_strips_real_jats_markup() -> None:
    """真 JATS XML：`<jats:p>` 这类标签要被剥掉。"""
    raw = '<jats:p>Success in metal additive manufacturing.</jats:p>'
    assert clean_abstract(raw) == "Success in metal additive manufacturing."


def test_unescapes_html_string_before_stripping() -> None:
    """**被转义的 HTML 字符串**必须整体还原后再剥。

    这是 2026-12-07 那次缺陷的本体：Crossref 上有期刊把整段 HTML
    存成字符串交上来（`&lt;div class="section abstract"&gt;…`）。
    只跑 `<[^>]+>` 匹配不到任何东西（里面没有 `<`），于是整串实体入库，
    最终显示在 `/briefs` 的「摘要」列里。
    """
    raw = (
        '&lt;div class="section abstract"&gt;&lt;div class="htmlview paragraph"&gt;'
        "Success in metal additive manufacturing.&lt;/div&gt;&lt;/div&gt;"
    )
    out = clean_abstract(raw)
    assert out == "Success in metal additive manufacturing."
    # 反向断言：不能残留任何实体或标签
    assert "&lt;" not in (out or "")
    assert "<" not in (out or "")
    assert "section abstract" not in (out or "")


def test_plain_text_passes_through() -> None:
    """纯文本摘要一字不动（除了空白压缩）。"""
    assert clean_abstract("Plain abstract text.") == "Plain abstract text."


def test_entities_in_plain_text_are_decoded() -> None:
    """纯文本里的 `&amp;` 要还原成 `&` —— 那本来就是它该显示的样子。"""
    assert clean_abstract("A &amp; B study on porosity") == "A & B study on porosity"


def test_nested_entity_is_fully_decoded() -> None:
    """剥完标签可能又露出新的一层实体（`&amp;lt;` → `&lt;` → `<` 再被剥）。"""
    raw = "&lt;p&gt;Nested &amp;amp; entity&lt;/p&gt;"
    out = clean_abstract(raw)
    assert out == "Nested & entity"


@pytest.mark.parametrize("raw", [None, "", "   ", "\n\t "])
def test_empty_inputs_return_none(raw: str | None) -> None:
    """空输入返回 None，而不是空串 —— 库列是 nullable，两者语义不同。"""
    assert clean_abstract(raw) is None


def test_whitespace_is_collapsed() -> None:
    """多行 / 多空格的摘要压成一行：列表、表格里都不该出现换行。"""
    raw = "<jats:p>Line one.\n\n   Line   two.</jats:p>"
    assert clean_abstract(raw) == "Line one. Line two."
