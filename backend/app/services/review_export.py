"""综述导出：Word 与 LaTeX（C-2）。

## 为什么值得做

综述在库里是结构化 JSON，学生要交给导师时只能截图或手抄。导出把"系统里的产出"变成
"能直接发出去的文件"，这是产出链路真正闭环的一步。

## 结构来源

`reviews.content` 的键由提示词约定（见 `prompts.REVIEW_USER_TEMPLATE`）：
`sections` / `comparison_table` / `timeline` / `research_gaps`，另加引用登记表。
导出实现**逐键容错**：任何键缺失或类型不符都跳过该块，不抛错——历史综述可能由不同
提示词版本生成，字段本就不齐。

## 中文字体

python-docx 的 `font.name` 只管西文，中文要走 `w:eastAsia`。不设会导致 Word 里中文
回退成默认字体、字号错乱。这里统一设为宋体 + Times New Roman 的组合。
"""

from __future__ import annotations

import io
import logging
from typing import Any

logger = logging.getLogger(__name__)

# LaTeX 特殊字符转义表：不转义会把 & 当成对齐符、把 % 之后的正文全部注释掉
_LATEX_ESCAPE = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def to_latex(review) -> str:
    """生成可直接粘贴进论文的 LaTeX 片段（非完整可编译文档）。"""
    content = review.content if isinstance(review.content, dict) else {}
    lines: list[str] = []
    lines.append(f"% {_esc(review.title)}")
    lines.append(f"% 主题：{_esc(review.topic)}｜文献 {review.document_count} 篇｜片段 {review.chunk_count} 段")
    lines.append("")

    sections = content.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if not isinstance(section, dict):
                continue
            heading = _esc(str(section.get("heading") or "未命名章节"))
            body = str(section.get("content") or "")
            lines.append(f"\\subsection*{{{heading}}}")
            lines.append(_esc(body))
            lines.append("")

    table = content.get("comparison_table")
    if isinstance(table, dict):
        columns = table.get("columns")
        rows = table.get("rows")
        if isinstance(columns, list) and isinstance(rows, list) and columns:
            lines.append("\\subsection*{方法对比}")
            spec = "l" * len(columns)
            lines.append(f"\\begin{{tabular}}{{{spec}}}")
            lines.append("\\hline")
            lines.append(" & ".join(_esc(str(col)) for col in columns) + r" \\")
            lines.append("\\hline")
            for row in rows:
                if isinstance(row, list):
                    cells = [_esc(str(cell)) for cell in row[: len(columns)]]
                    lines.append(" & ".join(cells) + r" \\")
            lines.append("\\hline")
            lines.append("\\end{tabular}")
            lines.append("")

    timeline = content.get("timeline")
    if isinstance(timeline, list) and timeline:
        lines.append("\\subsection*{时间线}")
        lines.append("\\begin{itemize}")
        for item in timeline:
            if isinstance(item, dict):
                year = item.get("year")
                event = _esc(str(item.get("event") or ""))
                prefix = f"{year}：" if year is not None else ""
                lines.append(f"  \\item {prefix}{event}")
        lines.append("\\end{itemize}")
        lines.append("")

    gaps = content.get("research_gaps")
    if isinstance(gaps, list) and gaps:
        lines.append("\\subsection*{研究空白}")
        lines.append("\\begin{itemize}")
        for gap in gaps:
            lines.append(f"  \\item {_esc(str(gap))}")
        lines.append("\\end{itemize}")
        lines.append("")

    citations = content.get("citations")
    if isinstance(citations, list) and citations:
        lines.append("\\subsection*{引用来源}")
        lines.append("\\begin{itemize}")
        for item in citations:
            lines.append(f"  \\item {_esc(_citation_text(item))}")
        lines.append("\\end{itemize}")

    return "\n".join(lines)


def to_docx(review) -> bytes:
    """生成 .docx 字节流。"""
    from docx import Document
    from docx.shared import Pt

    content = review.content if isinstance(review.content, dict) else {}
    document = Document()

    # 中文字体必须单独设 eastAsia，否则 Word 里会回退成默认字体
    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(10.5)
    _set_east_asian(normal, "宋体")

    document.add_heading(str(review.title), level=0)
    meta = (
        f"主题：{review.topic}｜文献 {review.document_count} 篇｜"
        f"片段 {review.chunk_count} 段"
    )
    if review.model:
        meta += f"｜模型 {review.model}"
    if review.prompt_version:
        meta += f"｜提示词 {review.prompt_version}"
    document.add_paragraph(meta)

    sections = content.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if not isinstance(section, dict):
                continue
            document.add_heading(str(section.get("heading") or "未命名章节"), level=1)
            body = str(section.get("content") or "")
            for paragraph in body.split("\n\n"):
                text = paragraph.strip()
                if text:
                    document.add_paragraph(text)

    table = content.get("comparison_table")
    if isinstance(table, dict):
        columns = table.get("columns")
        rows = table.get("rows")
        if isinstance(columns, list) and isinstance(rows, list) and columns:
            document.add_heading("方法对比", level=1)
            grid = document.add_table(rows=1, cols=len(columns))
            grid.style = "Table Grid"
            for index, col in enumerate(columns):
                cell = grid.rows[0].cells[index]
                cell.text = str(col)
                for run in cell.paragraphs[0].runs:
                    run.bold = True
            for row in rows:
                if not isinstance(row, list):
                    continue
                cells = grid.add_row().cells
                for index, value in enumerate(row[: len(columns)]):
                    cells[index].text = str(value)

    timeline = content.get("timeline")
    if isinstance(timeline, list) and timeline:
        document.add_heading("时间线", level=1)
        for item in timeline:
            if isinstance(item, dict):
                year = item.get("year")
                event = str(item.get("event") or "")
                document.add_paragraph(
                    f"{year}：{event}" if year is not None else event, style="List Bullet"
                )

    gaps = content.get("research_gaps")
    if isinstance(gaps, list) and gaps:
        document.add_heading("研究空白", level=1)
        for gap in gaps:
            document.add_paragraph(str(gap), style="List Bullet")

    citations = content.get("citations")
    if isinstance(citations, list) and citations:
        document.add_heading("引用来源", level=1)
        for item in citations:
            document.add_paragraph(_citation_text(item), style="List Bullet")

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _set_east_asian(style, font_name: str) -> None:
    """给样式补上东亚字体，否则中文在 Word 里不一定按 font.name 显示。"""
    from docx.oxml.ns import qn

    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), font_name)


def _citation_text(item: Any) -> str:
    """把引用条目渲染成一行可读文本，字段缺失时不出现 None。"""
    if isinstance(item, str):
        return item
    if not isinstance(item, dict):
        return str(item)
    key = item.get("key")
    title = item.get("document_title") or item.get("title") or "未命名文献"
    authors = item.get("authors")
    year = item.get("year")
    venue = item.get("venue")
    doi = item.get("doi")

    parts: list[str] = []
    if key:
        parts.append(f"[{key}]")
    parts.append(str(title))
    if isinstance(authors, list) and authors:
        parts.append("、".join(str(a) for a in authors[:3]))
    if year:
        parts.append(str(year))
    if venue:
        parts.append(str(venue))
    if doi:
        parts.append(f"DOI: {doi}")
    return "，".join(parts)


def _esc(text: str) -> str:
    """LaTeX 转义。

    必须逐字符扫描，不能对整串做多轮 replace：
    `\\` → `\\textbackslash{}` 之后，替换结果里的花括号会被后续的 `{`/`}` 规则再次转义，
    产生 `\\textbackslash\\{\\}` 这种坏输出。逐字符只替换一次，天然避免二次转义。
    """
    return "".join(_LATEX_ESCAPE.get(char, char) for char in text)
