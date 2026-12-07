"""把结构化块写进 Word（B4-16c）。

## 分工

- `docx_blocks` 只**读**（HTML → 块），不碰 docx；
- 本模块只**写**（块 → docx），不解析 HTML。

这样「解析对不对」与「排版对不对」可以分开测 —— 而这两件事的失败表现完全不同：
解析错是内容丢了（表格变一段文字），排版错是内容在但看着不对（图超出页宽）。

## 三个必须自己算的地方

| 项 | 为什么不能交给 python-docx |
|---|---|
| 公式编号 | 它没有「居中公式 + 右对齐编号」这个原语，只能用**制表位**拼 |
| 表格合并 | `colspan/rowspan` 要自己算占位网格，直接 merge 会把后续单元格挤错位 |
| 图片宽度 | `add_picture` 不给宽度就按**像素/96dpi** 放大，300dpi 的图会撑破页面 |

## 公式三档的落点（见 `math_render`）

- ① OMML：`<m:oMath>` 直接 append 进 `<w:p>`，Word 里是可编辑的原生公式；
- ② PNG：按**物理尺寸**插图（不是按像素），字号才能与正文对齐；
- ③ 源码：写成 `$$…$$`，保留定界符让读者看出这是公式源码。
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from typing import Callable

from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.shared import Emu, Inches, Pt

from app.services import math_render
from app.services.docx_blocks import (
    STYLE_BODY,
    STYLE_BULLET,
    STYLE_CAPTION,
    STYLE_CODE,
    STYLE_H1,
    STYLE_H2,
    STYLE_H3,
    STYLE_NUMBER,
    STYLE_QUOTE,
    FormulaBlock,
    ImageBlock,
    ParagraphBlock,
    Segment,
    TableBlock,
)

logger = logging.getLogger(__name__)

# 图注字号（pt）。比正文小一号 —— 与期刊「图注 8pt / 正文 10pt」的比例一致
CAPTION_SIZE_PT = 9.0

# 插图最大高度占版心的比例。超过就压高度 —— 一张竖版大图能把整页顶掉
MAX_IMAGE_HEIGHT_RATIO = 0.6

_HEADING_STYLE = {STYLE_H1: "Heading 1", STYLE_H2: "Heading 2", STYLE_H3: "Heading 3"}
_PARAGRAPH_STYLE = {
    STYLE_BULLET: "List Bullet",
    STYLE_NUMBER: "List Number",
    STYLE_QUOTE: "Quote",
}


@dataclass
class MathReport:
    """这次导出里公式是怎么处理的。

    必须回给前端：用户打开 Word 发现公式是图片（不能改），得知道
    「是本机没有 Office 所以降档了」，而不是以为「系统把公式搞坏了」。
    """

    omml: int = 0
    png: int = 0
    text: int = 0
    # 落到 ③ 档的公式源码（最多留 10 条，够定位问题）
    degraded: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return self.omml + self.png + self.text

    def add(self, formula: math_render.RenderedFormula) -> None:
        if formula.kind == math_render.KIND_OMML:
            self.omml += 1
        elif formula.kind == math_render.KIND_PNG:
            self.png += 1
        else:
            self.text += 1
            if formula.tex and len(self.degraded) < 10:
                self.degraded.append(formula.tex)

    def summary(self) -> str:
        """一句人话，给日志与前端 toast 用。"""
        if self.total == 0:
            return "文中没有公式"
        parts = []
        if self.omml:
            parts.append(f"{self.omml} 个可在 Word 里编辑")
        if self.png:
            parts.append(f"{self.png} 个转成了图片（不可编辑）")
        if self.text:
            parts.append(f"{self.text} 个只保留了源码")
        return f"共 {self.total} 个公式：" + "，".join(parts)

    def as_dict(self) -> dict[str, object]:
        return {
            "total": self.total,
            "omml": self.omml,
            "png": self.png,
            "text": self.text,
            "degraded": self.degraded,
            "summary": self.summary(),
        }


class BodyWriter:
    """一次导出过程的上下文（公式编号、版心宽度、图库取图）。

    ## 为什么要跨章复用同一个实例

    公式编号是**全篇连续**的（`(1)(2)…`），而 Word 是按章写的。
    每章 new 一个 writer 会让编号在每章开头回到 (1) —— 与预览里的
    「全篇连续」不一致，而投稿要求是后者。
    """

    def __init__(
        self,
        document,
        *,
        report: MathReport,
        figure_loader: Callable[[str], bytes | None] | None = None,
        caption_size_pt: float = CAPTION_SIZE_PT,
    ) -> None:
        self.document = document
        self.report = report
        self.figure_loader = figure_loader
        self.caption_size_pt = caption_size_pt
        self.formula_number = 0
        section = document.sections[0]
        self.content_width = Emu(
            section.page_width - section.left_margin - section.right_margin
        )

    # ---------------------------------------------------------------- 版心

    def _blank_paragraph(self, style: str | None = None):
        paragraph = self.document.add_paragraph(style=style)
        # 正文样式自带首行缩进；表格/图注/公式段落一律不要缩进
        paragraph.paragraph_format.first_line_indent = Pt(0)
        return paragraph

    # ---------------------------------------------------------------- 分发

    def write(self, blocks: list) -> None:
        """按块类型分派。顺序即文档顺序。"""
        for block in blocks:
            if isinstance(block, FormulaBlock):
                self.write_formula(block)
            elif isinstance(block, TableBlock):
                self.write_table(block)
            elif isinstance(block, ImageBlock):
                self.write_image(block)
            else:
                self.write_paragraph(block)

    # ---------------------------------------------------------------- 段落

    def write_paragraph(self, block: ParagraphBlock) -> None:
        if not block.segments:
            # 空段落（`<hr>` 的近似）：加一个真的空段落，别加两个
            self.document.add_paragraph()
            return

        style_name = _HEADING_STYLE.get(block.style) or _PARAGRAPH_STYLE.get(block.style)
        paragraph = (
            self.document.add_paragraph(style=style_name)
            if style_name is not None
            else self.document.add_paragraph()
        )

        if block.style != STYLE_BODY:
            paragraph.paragraph_format.first_line_indent = Pt(0)

        if block.style == STYLE_CAPTION:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            paragraph.paragraph_format.space_before = Pt(3)
            paragraph.paragraph_format.space_after = Pt(8)
        if block.style == STYLE_CODE:
            paragraph.paragraph_format.left_indent = Inches(0.2)

        for segment in block.segments:
            if segment.kind == "text":
                self._add_text(paragraph, segment, small=block.style == STYLE_CAPTION)
            else:
                self._add_inline_math(paragraph, segment.tex)

    def _add_text(self, paragraph, segment: Segment, *, small: bool = False) -> None:
        # 段内软换行（`<br>`）在块解析里是 "\n"，这里转成 Word 的换行符。
        # 不能用 `add_run("a\nb")` —— python-docx 会把 \n 当普通字符，
        # 在 Word 里显示成一个空格
        parts = segment.text.split("\n")
        for index, part in enumerate(parts):
            if index > 0:
                paragraph.add_run().add_break()
            if part == "":
                continue
            run = paragraph.add_run(part)
            if segment.bold:
                run.bold = True
            if segment.italic:
                run.italic = True
            if segment.underline:
                run.underline = True
            if segment.superscript:
                run.font.superscript = True
            if segment.subscript:
                run.font.subscript = True
            if segment.code:
                # 等宽字体只管西文；中文仍走正文字体（否则 Word 会回退成宋体，
                # 而 code 里混中文时看起来像「一半等宽一半不等宽」）
                run.font.name = "Consolas"
            if small:
                run.font.size = Pt(self.caption_size_pt)

    # ---------------------------------------------------------------- 公式

    def _render(self, tex: str, *, display: bool) -> math_render.RenderedFormula:
        formula = math_render.render_formula(tex, display=display)
        self.report.add(formula)
        return formula

    def _attach_omml(self, paragraph, omml: str) -> bool:
        """把 OMML 片段 append 到段落里。失败返回 False（由调用方降档）。"""
        try:
            from docx.oxml import parse_xml

            paragraph._p.append(parse_xml(omml))
            return True
        except Exception as error:
            logger.debug("OMML 片段写进 docx 失败（%s）", error)
            return False

    def _add_inline_math(self, paragraph, tex: str) -> None:
        formula = self._render(tex, display=False)
        if formula.kind == math_render.KIND_OMML and formula.omml:
            if self._attach_omml(paragraph, formula.omml):
                return
        if formula.kind == math_render.KIND_PNG and formula.image is not None:
            self._add_picture_run(paragraph, formula.image)
            return
        # ③ 档（以及 ①② 写不进去时的兜底）：写源码
        paragraph.add_run(math_render.source_text(formula, display=False))

    def write_formula(self, block: FormulaBlock) -> None:
        """独立公式：居中 + 右侧编号。

        ## 为什么用制表位而不是「居中段落 + 右对齐段落」

        两段的话，公式与编号在垂直方向上不一定对齐（公式高了编号会掉到中间）。
        一段里用「居中制表位 + 右对齐制表位」是 Word 里做这件事的标准做法，
        也是投稿模板的常见形态 —— 编号始终贴右边界。
        """
        self.formula_number += 1
        number = self.formula_number
        formula = self._render(block.tex, display=True)

        paragraph = self._blank_paragraph()
        center = Emu(int(self.content_width / 2))
        paragraph.paragraph_format.tab_stops.add_tab_stop(center, WD_TAB_ALIGNMENT.CENTER)
        paragraph.paragraph_format.tab_stops.add_tab_stop(
            Emu(int(self.content_width)), WD_TAB_ALIGNMENT.RIGHT
        )
        paragraph.paragraph_format.space_before = Pt(6)
        paragraph.paragraph_format.space_after = Pt(6)
        # 制表位靠左边界起算，而左边界是页边距 —— 段落不能有缩进，否则整体右移
        paragraph.paragraph_format.left_indent = Pt(0)

        paragraph.add_run("\t")
        written = False
        if formula.kind == math_render.KIND_OMML and formula.omml:
            written = self._attach_omml(paragraph, formula.omml)
        if not written and formula.kind == math_render.KIND_PNG and formula.image is not None:
            self._add_picture_run(paragraph, formula.image)
            written = True
        if not written:
            paragraph.add_run(math_render.source_text(formula, display=True))

        paragraph.add_run(f"\t({number})")

    def _add_picture_run(self, paragraph, image: math_render.MathImage) -> None:
        run = paragraph.add_run()
        # **按物理尺寸**插图：300dpi 的图如果按 96dpi 换算会放大三倍
        run.add_picture(
            io.BytesIO(image.data),
            width=Inches(image.width_inch),
            height=Inches(image.height_inch),
        )

    # ---------------------------------------------------------------- 图片

    def write_image(self, block: ImageBlock) -> None:
        data = block.data
        # 图库里有原图就用原图（正文里存的是降采样版，见 B4-16a）
        if block.figure_id and self.figure_loader is not None:
            try:
                original = self.figure_loader(block.figure_id)
            except Exception as error:  # 取原图失败不该让整篇导出失败
                logger.warning("取图库原图失败（%s）：%s", block.figure_id, error)
                original = None
            if original:
                data = original
                # **换图必须重取尺寸**：`block.width_px` 是正文里那张缩略图的
                # （900px 上限），拿它去排原图（2000px）会把原图压成半页宽 ——
                # 看起来像「原图没生效」。这条是测试抓出来的
                from app.services.docx_blocks import _png_size

                block.width_px, block.height_px = _png_size(original)

        if not data:
            # 取不到字节：写一行说明，而不是静默留白。
            # 静默留白在 Word 里就是「这里什么都没有」，用户以为是排版把图弄丢了
            paragraph = self._blank_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = paragraph.add_run(f"[插图缺失{('：' + block.alt) if block.alt else ''}]")
            run.italic = True
            run.font.size = Pt(self.caption_size_pt)
            return

        width, height = block.width_px, block.height_px
        if width <= 0 or height <= 0:
            # 正文里存的 data URL 没带尺寸（老数据），现读一次
            from app.services.docx_blocks import _png_size

            width, height = _png_size(data)

        paragraph = self._blank_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_before = Pt(6)
        paragraph.paragraph_format.space_after = Pt(0)

        run = paragraph.add_run()
        if width > 0 and height > 0:
            # 96dpi 是图片的「自然尺寸」假设：data URL 里的图没有 dpi 信息，
            # 按浏览器习惯用 96。再按版心宽度与最大高度**双向**收敛 ——
            # 只限宽度的话，一张 800×3000 的长图会占满一页
            natural_width = Inches(width / 96.0)
            target = natural_width
            if target > self.content_width:
                target = self.content_width
            max_height = Emu(
                int(
                    (self.document.sections[0].page_height
                     - self.document.sections[0].top_margin
                     - self.document.sections[0].bottom_margin)
                    * MAX_IMAGE_HEIGHT_RATIO
                )
            )
            scaled_height = Emu(int(target * height / width)) if width else 0
            if scaled_height and scaled_height > max_height:
                target = Emu(int(max_height * width / height))
            run.add_picture(io.BytesIO(data), width=target)
        else:
            # 尺寸读不出来就按版心宽放 —— 总比不显示好
            run.add_picture(io.BytesIO(data), width=self.content_width)

        if block.alt:
            # 替代文本写进 docx 的 `descr`，Word 的无障碍检查与「图注丢失」时能靠它认
            try:
                inline_shapes = self.document.inline_shapes
                if len(inline_shapes) > 0:
                    inline_shapes[len(inline_shapes) - 1]._inline.docPr.set(
                        "descr", block.alt
                    )
            except Exception:  # pragma: no cover - 属性名变化时不影响导出
                pass

    # ---------------------------------------------------------------- 表格

    def write_table(self, block: TableBlock) -> None:
        if not block.rows:
            return

        columns = max(sum(cell.colspan for cell in row) for row in block.rows)
        if columns <= 0:
            return

        table = self.document.add_table(rows=len(block.rows), cols=columns)
        # 三线表由模板决定外观，但**框线必须有** —— 计划表的验收标准就是
        # 「导出 Word 打开后表格有框线」。Table Grid 是 Word 内置的带框线样式
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        # 表格宽度铺满版心
        table.autofit = True

        # 占位网格：`None` 表示这一格被左边的 colspan 或上面的 rowspan 占了
        occupied: dict[tuple[int, int], bool] = {}
        for row_index, row in enumerate(block.rows):
            column_index = 0
            for cell in row:
                while occupied.get((row_index, column_index)):
                    column_index += 1
                if column_index >= columns:
                    break
                target = table.cell(row_index, column_index)
                span_right = min(column_index + cell.colspan - 1, columns - 1)
                span_bottom = min(row_index + cell.rowspan - 1, len(block.rows) - 1)
                for r in range(row_index, span_bottom + 1):
                    for c in range(column_index, span_right + 1):
                        if (r, c) != (row_index, column_index):
                            occupied[(r, c)] = True
                if span_right > column_index or span_bottom > row_index:
                    target = target.merge(table.cell(span_bottom, span_right))

                self._fill_cell(target, cell, header=cell.header or row_index < block.header_rows)
                column_index = span_right + 1

        # 表格后面补一个空段落：Word 里表格紧跟下一个标题时，
        # 标题会贴到表格下边框上（Word 没有「表格后间距」这个属性）
        spacer = self.document.add_paragraph()
        spacer.paragraph_format.space_after = Pt(6)

    def _fill_cell(self, cell, data, *, header: bool) -> None:
        first = True
        for segments in data.paragraphs:
            paragraph = cell.paragraphs[0] if first else cell.add_paragraph()
            first = False
            paragraph.paragraph_format.first_line_indent = Pt(0)
            paragraph.paragraph_format.space_after = Pt(0)
            for segment in segments:
                if segment.kind == "text":
                    run = paragraph.add_run(segment.text)
                    run.bold = True if header else segment.bold or None
                    run.italic = segment.italic or None
                    run.underline = segment.underline or None
                    if segment.superscript:
                        run.font.superscript = True
                    if segment.subscript:
                        run.font.subscript = True
                else:
                    self._add_inline_math(paragraph, segment.tex)
            if not segments:
                paragraph.add_run("")


def write_blocks(
    document,
    blocks: list[ParagraphBlock | TableBlock | ImageBlock | FormulaBlock],
    *,
    report: MathReport,
    figure_loader: Callable[[str], bytes | None] | None = None,
    caption_size_pt: float = CAPTION_SIZE_PT,
) -> MathReport:
    """单章用法：建一个 writer 写完就丢。跨章请自己复用 `BodyWriter`。"""
    writer = BodyWriter(
        document,
        report=report,
        figure_loader=figure_loader,
        caption_size_pt=caption_size_pt,
    )
    writer.write(blocks)
    return report
