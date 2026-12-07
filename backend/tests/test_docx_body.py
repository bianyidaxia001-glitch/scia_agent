"""导出 Word 的结构化正文（B4-16c）。

## 三块重点

1. **结构没丢**：表格有行/列/合并、插图真的插进去、公式进了 `m:oMath`；
2. **公式三档降级按顺序落**，且降级时**不抛异常**（写错一个公式不该让整篇导出失败）；
3. **编号全篇连续**，而且是「居中制表位 + 右对齐编号」那套（不是两段各排各的）。

## 为什么这些断言必须读 docx 的 XML

`python-docx` 的 `paragraph.text` **不包含公式**（`m:oMath` 是独立命名空间，
不是 `w:t`）。只看 `.text` 会得到「公式全丢了」的错觉 —— 反过来，
写测试时如果只用 `.text` 断言，就验不出「公式到底进没进去」。
"""

from __future__ import annotations

import io
import uuid

import pytest
from docx import Document
from docx.shared import Pt

from app.services import docx_blocks, math_render
from app.services.docx_blocks import (
    FormulaBlock,
    ImageBlock,
    ParagraphBlock,
    TableBlock,
    parse_blocks,
    split_math_text,
)
from app.services.docx_body import BodyWriter, MathReport, write_blocks

M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"


def _png(width: int = 120, height: int = 80, color: str = "#1f4e79") -> bytes:
    """造一张真 PNG（1×1 的假字节会让 Pillow 报错，而我们要测尺寸逻辑）。"""
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _data_url(data: bytes) -> str:
    import base64

    return "data:image/png;base64," + base64.b64encode(data).decode()


def _render(html: str, *, report: MathReport | None = None, heading: bool = True):
    """把一段正文写进一个空文档，返回 (docx 字节, 报告)。"""
    document = Document()
    if heading:
        document.add_heading("测试论文", level=0)
        document.add_heading("第一章", level=1)
    math_report = report if report is not None else MathReport()
    write_blocks(document, parse_blocks(html), report=math_report)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue(), math_report


def _open(data: bytes):
    assert data[:2] == b"PK"
    return Document(io.BytesIO(data))


def _body_xml(document) -> str:
    return document.element.body.xml


# ---------------------------------------------------------------------------
# 解析层
# ---------------------------------------------------------------------------


class TestSplitMath:
    def test_inline_and_display(self):
        segments = split_math_text("前 $x$ 中 $$y$$ 后")
        assert [s.kind for s in segments] == ["text", "math", "text", "math", "text"]
        assert segments[1].tex == "x"
        assert segments[3].tex == "y"

    def test_money_is_not_math(self):
        # `$5 与 $6`：首尾空白，是金额
        assert all(s.kind == "text" for s in split_math_text("成本 $5 与 $6 之间"))

    def test_escaped_dollar(self):
        segments = split_math_text(r"价格 \$100 到 \$200")
        assert all(s.kind == "text" for s in segments)

    def test_double_dollar_not_split_into_two_inline(self):
        # `$$x$$` 若被行内分支先匹配，会得到两个空公式 + 一个 x
        segments = split_math_text("$$x$$")
        assert len(segments) == 1
        assert segments[0].kind == "math"
        assert segments[0].tex == "x"


class TestParseBlocks:
    def test_plain_text_keeps_less_than(self):
        # `p < 0.05` 必须原样保留 —— 这是「判据不能看含不含 <」的直接后果
        blocks = parse_blocks("回归系数 p < 0.05，显著\n\n第二段")
        assert all(isinstance(b, ParagraphBlock) for b in blocks)
        assert blocks[0].plain == "回归系数 p < 0.05，显著"
        assert len(blocks) == 2

    def test_table_with_header_and_colspan(self):
        blocks = parse_blocks(
            "<table><tr><th>参数</th><th>值</th></tr>"
            '<tr><td colspan="2">跨列</td></tr></table>'
        )
        assert len(blocks) == 1
        table = blocks[0]
        assert isinstance(table, TableBlock)
        assert table.header_rows == 1
        assert table.rows[0][0].header is True
        assert table.rows[1][0].colspan == 2

    def test_image_then_caption_style(self):
        html = f'<img src="{_data_url(_png())}" alt="示意"><p>图 1 · 熔池形貌</p>'
        blocks = parse_blocks(html)
        assert isinstance(blocks[0], ImageBlock)
        assert blocks[0].data is not None
        assert blocks[0].alt == "示意"
        assert isinstance(blocks[1], ParagraphBlock)
        assert blocks[1].style == docx_blocks.STYLE_CAPTION

    def test_paragraph_that_only_starts_with_tu_is_not_caption(self):
        # 没有前置图片时，以「图 3」开头的段落是正文，不是图注
        blocks = parse_blocks("<p>图 3 所示为不同扫描策略下的熔池形貌。</p>")
        assert isinstance(blocks[0], ParagraphBlock)
        assert blocks[0].style != docx_blocks.STYLE_CAPTION

    def test_display_formula_becomes_formula_block(self):
        blocks = parse_blocks("<p>$$E = mc^2$$</p>")
        assert isinstance(blocks[0], FormulaBlock)
        assert blocks[0].tex == "E = mc^2"

    def test_inline_formula_stays_in_paragraph(self):
        blocks = parse_blocks("<p>其中 $x$ 为系数</p>")
        assert isinstance(blocks[0], ParagraphBlock)
        assert [s.kind for s in blocks[0].segments] == ["text", "math", "text"]

    def test_formatting_flags(self):
        blocks = parse_blocks("<p><strong>粗</strong><em>斜</em><u>下</u></p>")
        segments = blocks[0].segments
        assert segments[0].bold is True
        assert segments[1].italic is True
        assert segments[2].underline is True

    def test_references_per_line_and_math_demoted(self):
        blocks = parse_blocks("[1] 甲. 论文 $5. 2020.\n[2] 乙", per_line=True)
        assert len(blocks) == 2
        assert blocks[0].plain == "[1] 甲. 论文 $5. 2020."
        # 公式降级：条目标题里的 `$` 是普通字符，不当公式
        assert all(s.kind == "text" for s in blocks[0].segments)


# ---------------------------------------------------------------------------
# 写出层：结构
# ---------------------------------------------------------------------------


class TestWriteStructure:
    def test_table_has_grid_style_and_merged_cell(self):
        data, _report = _render(
            "<table><tr><th>参数</th><th>值</th></tr>"
            '<tr><td colspan="2">跨列说明</td></tr>'
            "<tr><td>功率</td><td>200 W</td></tr></table>"
        )
        document = _open(data)
        assert len(document.tables) == 1
        table = document.tables[0]
        # 「有框线」= Table Grid 样式。默认的 Normal Table 是无框线的，
        # 导出后 Word 里看起来像一堆散字
        assert table.style.name == "Table Grid"
        assert len(table.rows) == 3
        assert [cell.text for cell in table.rows[0].cells] == ["参数", "值"]
        # 合并后两格是同一个单元格对象
        assert table.cell(1, 0)._tc is table.cell(1, 1)._tc
        assert table.cell(1, 0).text == "跨列说明"

    def test_image_is_inserted_with_native_size(self):
        png = _png(600, 400)
        data, _report = _render(
            f'<img src="{_data_url(png)}" alt="示意"><p>图 1 · 示意</p>'
        )
        document = _open(data)
        assert len(document.inline_shapes) == 1
        shape = document.inline_shapes[0]
        # 600px @96dpi = 6.25in，版心 6.3in 左右，应当**不缩放**
        assert 5.8 < shape.width.inches < 6.6
        # 宽高比保住了（400/600）
        assert abs(shape.height.inches / shape.width.inches - 400 / 600) < 0.02

    def test_missing_image_bytes_writes_notice(self):
        # 取不到字节时写一行说明，而不是静默留白
        document = Document()
        write_blocks(
            document,
            [ImageBlock(data=None, alt="示意图")],
            report=MathReport(),
        )
        text = "\n".join(p.text for p in document.paragraphs)
        assert "插图缺失" in text
        assert "示意图" in text

    def test_heading_levels_map_to_word_styles(self):
        data, _report = _render("<h2>二级</h2><h3>三级</h3><p>正文</p>")
        document = _open(data)
        styles = [p.style.name for p in document.paragraphs if p.text.strip()]
        assert "Heading 2" in styles
        assert "Heading 3" in styles


# ---------------------------------------------------------------------------
# 写出层：公式
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not math_render.omml_available(), reason="本机没有 MML2OMML.XSL")
class TestFormulaOmml:
    def test_display_formula_becomes_omath_with_number(self):
        data, report = _render("<p>$$E = mc^2$$</p>")
        document = _open(data)
        xml = _body_xml(document)
        assert "<m:oMath" in xml
        # **不能是 oMathPara**：那个会自己占满整行，把右对齐的编号挤到下一行
        assert "oMathPara" not in xml
        assert report.omml == 1
        # 编号在段落文本里（`\t\t(1)`：两个制表符夹着公式）
        assert any("(1)" in p.text for p in document.paragraphs)

    def test_numbers_are_continuous_across_sections(self):
        # 编号全篇连续：两章各一个公式 → (1)(2)，不是 (1)(1)
        document = Document()
        report = MathReport()
        writer = BodyWriter(document, report=report)
        document.add_heading("第一章", level=1)
        writer.write(parse_blocks("<p>$$a$$</p>"))
        document.add_heading("第二章", level=1)
        writer.write(parse_blocks("<p>$$b$$</p>"))
        # 注意不能用 `.strip()` 再判 `startswith("\t")` —— strip 会把制表符
        # 一起去掉，判据恒假（第一版就这么写的，得到空列表还以为是编号没生效）
        numbers = [p.text for p in document.paragraphs if p.text.startswith("\t")]
        assert numbers == ["\t\t(1)", "\t\t(2)"]

    def test_tab_stops_center_and_right(self):
        data, _report = _render("<p>$$a=b$$</p>")
        document = _open(data)
        paragraph = next(p for p in document.paragraphs if "(1)" in p.text)
        stops = list(paragraph.paragraph_format.tab_stops)
        assert len(stops) == 2
        kinds = {stop.alignment for stop in stops}
        # CENTER=1, RIGHT=2。两个都要有 —— 只给一个制表位的话，
        # 编号不会贴右边界（Word 会按默认制表位排，位置随公式长度变）
        assert len(kinds) == 2

    def test_inline_formula_has_no_number(self):
        data, report = _render("<p>其中 $x$ 为系数</p>")
        document = _open(data)
        assert "<m:oMath" in _body_xml(document)
        assert report.omml == 1
        assert not any("(" in p.text for p in document.paragraphs if "系数" in p.text)


class TestFormulaDegrade:
    def test_falls_back_to_source_text_when_nothing_available(self, monkeypatch):
        # 模拟「本机既没 Office 也没 matplotlib」：公式必须写成源码，
        # 且**不能抛异常**（写错一个公式不该让整篇导出失败）
        monkeypatch.setattr(math_render, "omml_available", lambda: False)
        monkeypatch.setattr(math_render, "png_available", lambda: False)
        data, report = _render("<p>$$E = mc^2$$</p>")
        document = _open(data)
        assert report.text == 1
        assert report.degraded == ["E = mc^2"]
        assert any("$$E = mc^2$$" in p.text for p in document.paragraphs)
        assert "<m:oMath" not in _body_xml(document)

    def test_cjk_formula_skips_png(self, monkeypatch):
        # 含中文的公式转 PNG 会渲成方框（matplotlib 没有汉字字形），
        # 所以宁可写源码
        monkeypatch.setattr(math_render, "omml_available", lambda: False)
        monkeypatch.setattr(math_render, "png_available", lambda: True)
        formula = math_render.render_formula(r"\text{熔池温度}")
        assert formula.kind == math_render.KIND_TEXT
        assert "中文" in formula.reason

    def test_png_when_omml_missing(self, monkeypatch):
        monkeypatch.setattr(math_render, "omml_available", lambda: False)
        monkeypatch.setattr(math_render, "png_available", lambda: True)
        data, report = _render("<p>$$E = mc^2$$</p>")
        document = _open(data)
        assert report.png == 1
        assert len(document.inline_shapes) == 1
        # 编号仍然要给 —— 「转成图片」不等于「不用编号」
        assert any("(1)" in p.text for p in document.paragraphs)

    def test_broken_formula_does_not_raise(self):
        # `\begin{aligned}` 会让 latex2mathml 产出非法 XML（实测），
        # 转为 Png 或源码，但**不能让导出失败**
        data, report = _render(r"<p>$$\begin{aligned} a &= b \end{aligned}$$</p>")
        assert data[:2] == b"PK"
        assert report.text + report.png + report.omml == 1


class TestMathReport:
    def test_summary_is_human_readable(self):
        report = MathReport(omml=2, png=1, text=3)
        text = report.summary()
        assert "共 6 个公式" in text
        assert "2 个可在 Word 里编辑" in report.summary()
        assert "1 个转成了图片" in report.summary()
        assert "3 个只保留了源码" in report.summary()

    def test_empty_summary(self):
        assert "没有公式" in MathReport().summary()

    def test_degraded_list_is_capped(self):
        report = MathReport()
        for index in range(20):
            report.add(
                math_render.RenderedFormula(kind=math_render.KIND_TEXT, tex=f"x_{index}")
            )
        assert len(report.degraded) == 10
        assert report.text == 20


# ---------------------------------------------------------------------------
# 原图回取
# ---------------------------------------------------------------------------


class TestFigureLoader:
    def test_loader_replaces_embedded_thumbnail(self):
        embedded = _png(100, 60, "#ff0000")
        original = _png(800, 480, "#00ff00")
        document = Document()
        math_report = MathReport()
        write_blocks(
            document,
            parse_blocks(f'<img src="{_data_url(embedded)}" data-fig-id="{uuid.uuid4()}">'),
            report=math_report,
            figure_loader=lambda _fid: original,
        )
        assert len(document.inline_shapes) == 1
        # 原图 800px @96dpi = 8.33in，超过版心 → 按版心宽放；
        # 内嵌缩略图 100px 只有 1.04in —— 尺寸差异能证明用的是原图
        assert document.inline_shapes[0].width.inches > 4

    def test_loader_failure_falls_back_to_embedded(self):
        embedded = _png(300, 200)
        document = Document()

        def boom(_fid: str):
            raise RuntimeError("库里没这张图")

        write_blocks(
            document,
            parse_blocks(f'<img src="{_data_url(embedded)}" data-fig-id="{uuid.uuid4()}">'),
            report=MathReport(),
            figure_loader=boom,
        )
        assert len(document.inline_shapes) == 1

    def test_loader_returning_none_falls_back(self):
        document = Document()
        write_blocks(
            document,
            parse_blocks(f'<img src="{_data_url(_png())}">'),
            report=MathReport(),
            figure_loader=lambda _fid: None,
        )
        assert len(document.inline_shapes) == 1


# ---------------------------------------------------------------------------
# 端到端：to_docx 走完整链路
# ---------------------------------------------------------------------------


class _Draft:
    def __init__(self, title="激光成形研究"):
        self.id = uuid.uuid4()
        self.title = title
        self.status = "drafting"
        self.target_venue = None
        self.template_key = "journal_cn"


class _Section:
    def __init__(self, kind: str, title: str, content: str):
        self.id = uuid.uuid4()
        self.section_kind = kind
        self.title = title
        self.content = content
        self.order_index = 0
        self.revision = 1


class TestToDocxEndToEnd:
    def test_full_document_has_table_image_formula(self):
        from app.services import paper_export

        png = _png(500, 300)
        sections = [
            _Section(
                "methods",
                "方法",
                "<p>本节用 <strong>激光</strong>，温度 $T > 1500$ K。</p>"
                "<p>$$E = mc^2$$</p>"
                "<table><tr><th>参数</th><th>值</th></tr>"
                "<tr><td>功率</td><td>200 W</td></tr></table>"
                f'<img src="{_data_url(png)}" alt="装置"><p>图 1 · 装置示意</p>',
            ),
            _Section("references", "参考文献", "<p>[1] 张三. 论文. 2020.</p>"),
        ]
        report = MathReport()
        data = paper_export.to_docx(_Draft(), sections, report=report)
        document = _open(data)

        xml = _body_xml(document)
        assert "<m:oMath" in xml, "公式没进 Word"
        assert len(document.tables) == 1, "表格丢了"
        assert len(document.inline_shapes) == 1, "插图丢了"
        texts = [p.text for p in document.paragraphs]
        assert any("图 1 · 装置示意" in t for t in texts), "图注丢了"
        assert any("[1] 张三" in t for t in texts), "参考文献丢了"
        assert report.total == 2  # 行内 1 + 独立 1

    def test_empty_sections_still_produce_valid_docx(self):
        from app.services import paper_export

        data = paper_export.to_docx(
            _Draft(), [_Section("methods", "方法", "")], report=MathReport()
        )
        document = _open(data)
        # 空章不输出标题（避免一串光秃秃的「3. 结果」）
        assert all(p.text.strip() != "方法" for p in document.paragraphs)
