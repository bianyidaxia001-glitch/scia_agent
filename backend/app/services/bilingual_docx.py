"""双语对照 Word 导出。

## 为什么需要这个（而不是复用 pdf_to_docx）

`pdf_to_docx.convert_pdf_to_docx()` 干的是「把 PDF 的版式搬进 Word」——
产出单语、保留分栏与图片位置。**它不是双语对照**。

需求方 11.13 点名要对标「小绿鲸」：

> 「你去看看一些这个，比如说"小绿鲸"做翻译的，你把那个用一下，他是拿 AI 翻译。」

小绿鲸最实用的产出物之一就是**双语稿**——左原文右译文的两列表格，
学生拿到能直接对照着读、能贴进自己的综述、能当翻译作业交上去。
所以这里是独立的一条链路：输入是已经翻好的段对，输出是两列表格 Word。

## 为什么不在这里调模型

翻译由前端逐段发起（`POST /translate/segments`），因为：
1. 用户可能只翻了 8 段，导出时就只导这 8 段 —— 不该偷偷跑一遍全译
2. 已经翻好的译文用户可能手动改过（虽然当前版本还不支持改），
   重新调模型会覆盖掉

所以本模块只做**排版**，不碰模型。
"""

from __future__ import annotations

import io
from dataclasses import dataclass

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

#: 中文字体。Word 的东亚字体要单独设 `w:eastAsia`，只设 font.name 对中文无效。
_CJK_FONT = "微软雅黑"


@dataclass(frozen=True)
class BilingualPair:
    """一段原文 + 对应译文。译文为 None 表示这段没翻。"""

    index: int
    source: str
    target: str | None


def _set_cjk_font(run) -> None:  # noqa: ANN001 - python-docx 的 Run 没有稳定类型导出
    """给 run 设中文字体。

    坑：`run.font.name = "微软雅黑"` 只影响西文，中文仍走主题字体（通常是宋体）。
    必须再写 `rPr/rFonts/@w:eastAsia` 才会生效。
    """
    run.font.name = _CJK_FONT
    run.font.size = Pt(10.5)
    element = run._element
    rpr = element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), _CJK_FONT)


def build_bilingual_docx(
    title: str,
    pairs: list[BilingualPair],
    *,
    source_label: str = "原文",
    target_label: str = "译文",
) -> io.BytesIO:
    """把段对排成两列表格，返回 BytesIO。

    排版决定：
    - **表格而不是交替段落**。段落式（原文一行、译文一行）在长文里很难对齐，
      尤其原文长短不一时读者会看串行；表格天然按行对齐。
    - **不设边框**？不 —— 保留细边框。实测去掉边框后，读者分不清
      「这两行是否同一段」，反而更难读。
    - **没翻的段落写「（未翻译）」而不是留空**。留空看起来像渲染失败。
    """
    doc = Document()

    # 标题
    heading = doc.add_paragraph()
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = heading.add_run(title)
    run.bold = True
    run.font.size = Pt(15)
    _set_cjk_font(run)

    # 说明行：让读者知道这份稿子是什么、有多少段没翻
    untranslated = sum(1 for pair in pairs if pair.target is None or pair.target.strip() == "")
    note = doc.add_paragraph()
    note.alignment = WD_ALIGN_PARAGRAPH.CENTER
    note_run = note.add_run(
        f"{source_label} / {target_label} 对照 · 共 {len(pairs)} 段"
        + (f"（其中 {untranslated} 段未翻译）" if untranslated else "")
    )
    note_run.font.size = Pt(9)
    note_run.font.color.rgb = None  # 用默认色，避免不同 Word 版本显示不一致
    _set_cjk_font(note_run)
    note_run.font.size = Pt(9)

    table = doc.add_table(rows=1, cols=2)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True

    header = table.rows[0].cells
    for cell, text in zip(header, (source_label, target_label), strict=True):
        cell.text = ""
        para = cell.paragraphs[0]
        run = para.add_run(text)
        run.bold = True
        _set_cjk_font(run)

    for pair in pairs:
        row = table.add_row().cells
        # 序号放在原文前面，方便对照时口头指代（「第 12 段」）
        source_para = row[0].paragraphs[0]
        seq_run = source_para.add_run(f"[{pair.index}] ")
        seq_run.font.size = Pt(9)
        _set_cjk_font(seq_run)
        seq_run.font.size = Pt(9)

        text_run = source_para.add_run(pair.source)
        _set_cjk_font(text_run)

        target_para = row[1].paragraphs[0]
        if pair.target is None or pair.target.strip() == "":
            miss = target_para.add_run("（未翻译）")
            miss.italic = True
            _set_cjk_font(miss)
            miss.font.size = Pt(9)
        else:
            t_run = target_para.add_run(pair.target)
            _set_cjk_font(t_run)

    # 两列等宽。Word 默认按内容自适应，长原文会把译文挤成一条缝。
    for column in table.columns:
        for cell in column.cells:
            cell.width = Cm(8)

    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer
