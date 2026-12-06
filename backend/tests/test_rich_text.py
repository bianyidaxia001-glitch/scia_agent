"""富文本 / 纯文本双形态解析（B4-11）。

这一层的每个函数都被导出、字数、版本对比三处依赖，判错的**后果是静默的**：
不报错，只是 Word 里多出字面量 `<p>`，或者字数虚高，或者整章挤成一段。
所以测试重点在误判边界上，而不在「能不能跑」。
"""

from __future__ import annotations

import pytest

from app.services.rich_text import (
    html_to_plain,
    is_rich_html,
    iter_blocks,
    plain_chars,
)


class TestIsRichHtml:
    def test_tiptap_paragraph_is_rich(self):
        assert is_rich_html("<p>熔池温度显著升高。</p>") is True

    @pytest.mark.parametrize(
        "tag", ["p", "h1", "h2", "h3", "h4", "ul", "ol", "blockquote", "pre", "div", "table"]
    )
    def test_all_block_containers_are_rich(self, tag: str):
        assert is_rich_html(f"<{tag}>x</{tag}>") is True

    def test_leading_whitespace_does_not_matter(self):
        # 从 Word / 网页粘进来的内容常带前导换行
        assert is_rich_html("\n\n  <p>正文</p>") is True

    def test_attributes_are_allowed(self):
        assert is_rich_html('<p style="text-indent:2em">正文</p>') is True

    # ---- 以下是真正容易误判的边界 ----

    def test_math_inequality_is_not_rich(self):
        """论文里写「p < 0.05」极其常见。

        用 ``"<" in content`` 判会把这类稿子全判成 HTML，然后
        ``html_to_plain`` 会把 ``< 0.05，差异显著。`` 直到下一个 ``>`` 之前
        的内容整段吃掉 —— 这是最贵的一种错。
        """
        assert is_rich_html("回归系数 p < 0.05，差异显著。") is False
        assert is_rich_html("当 a < b 时成立") is False
        assert is_rich_html("温度 > 1200℃ 时发生相变") is False

    def test_inline_tag_at_start_is_not_rich(self):
        # Tiptap 的块级容器永远在最外层；行内标签出现在开头说明是手打的
        assert is_rich_html("<strong>加粗</strong>不是块级") is False

    @pytest.mark.parametrize("value", ["", "   ", "\n\n", None])
    def test_empty_is_not_rich(self, value: str | None):
        assert is_rich_html(value) is False

    def test_plain_text_is_not_rich(self):
        assert is_rich_html("第一段\n\n第二段") is False


class TestHtmlToPlain:
    def test_paragraphs_separated_by_blank_line(self):
        # 与 to_docx 的 `\n\n` 口径必须一致，否则导出段数对不上
        assert html_to_plain("<p>第一段</p><p>第二段</p>") == "第一段\n\n第二段"

    def test_br_is_single_newline(self):
        assert html_to_plain("<p>第一行<br>第二行</p>") == "第一行\n第二行"
        assert html_to_plain("<p>第一行<br/>第二行</p>") == "第一行\n第二行"

    def test_list_items_become_paragraphs(self):
        assert html_to_plain("<ul><li>甲</li><li>乙</li></ul>") == "甲\n\n乙"

    def test_heading_is_a_block(self):
        assert html_to_plain("<h2>方法</h2><p>本文采用……</p>") == "方法\n\n本文采用……"

    def test_entities_are_decoded(self):
        # 富文本里 `&lt;` 是转义过的 `<`。纯文本要还原成真实字符，
        # 否则版本对比会把「同一句话」判成不同
        assert html_to_plain("<p>p &lt; 0.05</p>") == "p < 0.05"
        assert html_to_plain("<p>甲 &amp; 乙</p>") == "甲 & 乙"

    def test_nbsp_becomes_regular_space(self):
        # 不换成普通空格的话，它有宽度、进 diff 算改动，人眼却看不出差别
        assert html_to_plain("<p>前&nbsp;后</p>") == "前 后"

    def test_empty_paragraph_adds_no_blank_line(self):
        assert html_to_plain("<p>甲</p><p></p><p>乙</p>") == "甲\n\n乙"

    def test_nested_block_close_does_not_triple_newline(self):
        # `</li></ul></blockquote>` 连续收尾会叠出 `\n\n\n\n`
        assert html_to_plain("<blockquote><ul><li>一条</li></ul></blockquote>") == "一条"

    def test_plain_text_passes_through(self):
        assert html_to_plain("第一段\n\n第二段") == "第一段\n\n第二段"

    @pytest.mark.parametrize("value", ["", "   ", None])
    def test_empty_returns_empty(self, value: str | None):
        assert html_to_plain(value) == ""

    def test_script_content_is_dropped_by_tag_stripping(self):
        """去标签时 `alert(1)` 会留下来 —— 这是已知的、可接受的取舍。

        这个函数**只用于算字数与导出段落**，不用于渲染；前端渲染走
        DOMPurify 白名单。写这条测试是为了把能力边界钉死：
        别有人拿 `html_to_plain` 的输出直接 `v-html`。
        """
        result = html_to_plain("<p>正文</p><script>alert(1)</script>")
        assert "正文" in result
        # 标签本身被剥掉，内容是纯文本，再拼进 HTML 也不会执行
        assert "<script>" not in result


class TestPlainChars:
    def test_tags_are_not_counted(self):
        # `<p>` 的 3 个字符不该算进正文字数
        assert plain_chars("<p>四个汉字</p>") == 4

    def test_plain_text_counts_verbatim(self):
        assert plain_chars("四个汉字") == 4

    def test_empty_is_zero(self):
        assert plain_chars("") == 0
        assert plain_chars(None) == 0

    def test_empty_paragraph_is_zero(self):
        # Tiptap 空文档是 `<p></p>`；不归零会让空章被当成非空
        assert plain_chars("<p></p>") == 0

    def test_whitespace_is_trimmed(self):
        assert plain_chars("<p>  甲  </p>") == 1


class TestIterBlocks:
    def test_rich_text_splits_by_paragraph(self):
        assert iter_blocks("<p>甲</p><p>乙</p>") == ["甲", "乙"]

    def test_plain_text_splits_by_blank_line(self):
        assert iter_blocks("甲\n\n乙") == ["甲", "乙"]

    def test_single_newline_stays_inside_block(self):
        """段内软换行不切段。

        后端口径是「`\\n\\n` 分段、段内 `\\n` 换行」；按单换行切会把作者用
        Shift+Enter 写的软换行拆成独立段落，Word 里每行都缩进。
        """
        assert iter_blocks("第一行\n第二行") == ["第一行\n第二行"]

    def test_per_line_for_references(self):
        blocks = iter_blocks("[1] 张三. 论文. 2020.\n[2] 李四. 论文. 2021.", per_line=True)
        assert blocks == ["[1] 张三. 论文. 2020.", "[2] 李四. 论文. 2021."]

    def test_per_line_skips_blank_lines(self):
        assert iter_blocks("[1] 甲\n\n[2] 乙", per_line=True) == ["[1] 甲", "[2] 乙"]

    def test_rich_references_per_line(self):
        blocks = iter_blocks("<p>[1] 甲</p><p>[2] 乙</p>", per_line=True)
        assert blocks == ["[1] 甲", "[2] 乙"]

    def test_math_inequality_survives(self):
        # 这一条是保护 `is_rich_html` 判据的：含 `<` 的纯文本不能被当成标签删掉
        assert iter_blocks("if a < b\n\n第二段") == ["if a < b", "第二段"]

    @pytest.mark.parametrize("value", ["", "   ", None])
    def test_empty_returns_empty_list(self, value: str | None):
        assert iter_blocks(value) == []
