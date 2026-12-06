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

import csv
import io
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

#: 正文里的引用角标，与 `citation_audit.CITATION_RE` **同一格式**（`[K1]` / `[k12]`）。
#: 两处各写一套正则，改了一处另一处就开始漏判 —— 而漏判是静默的：
#: 页面照样显示、导出照样成功，只是某个角标没被算进去。
_CITE_MARK_RE = re.compile(r"\[[Kk](\d+)\]")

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


def normalize_citation_key(key: object) -> str:
    """`k12` / `K12` 统一成 `K12`；不是引用键就原样返回（去掉首尾空白）。

    公开（无下划线）是因为**接口层也要用**：详情响应给每条引用补 `number` 时，
    库里存的键可能是小写 `k1`，而映射表统一是大写 —— 不归一化就查不到，
    表现为「这条引用的编号是 null」，界面上显示成裸 `K1` 而正文里是 `[1]`。
    """
    text = str(key or "").strip()
    if len(text) > 1 and text[0] in "Kk" and text[1:].isdigit():
        return "K" + text[1:]
    return text


def citation_numbering(content: dict) -> dict[str, str]:
    """生成 `{"K6": "1", "K2": "2", ...}`：把引用键换成**给读者看的序号**（B4-6a）。

    ## 为什么要换

    `[K1]` 里的 `K` 是「key」的缩写，是**系统内部的登记号**，不是学术写作里的
    引用编号（国标、APA、IEEE 都是纯数字 `[1]`）。学生把这份 Word 直接交给导师，
    导师会看到一个论文里从没出现过的记号；而「引用来源」列表里还带着 `[K1]`，
    两边都得靠人脑做一次映射。

    ## 为什么按「首次出现顺序」而不是「K 序号」

    学术惯例是编号随正文出现顺序递增：读者从第一段往下读，看到的是 `[1]`、`[2]`……
    沿路递增。而 `K` 序号是**登记顺序**（检索命中的先后），两者完全无关 ——
    实测这份演示综述正文第一次出现的是 `K6`，若直接去掉前缀，开篇就是 `[6]`。
    所以 `K6 → 1`、`K2 → 2`、`K7 → 3`……

    ## 未登记的键保留 `K` 前缀

    正文里出现了、`citations` 里却没有的键（B4-4 的 `out_of_scope_keys`，
    通常是模型编的），**不分配新序号**：给了号，读者去文末列表里找不到对应条目。
    保留 `[K9]` 原样 —— 带 `K` 就不会与纯数字的 `[9]` 混淆，
    而且一眼能看出「这儿有个没登记的引用」。

    ## 返回的是字符串

    序号直接拼进正文，全程当字符串用，不做算术。
    """
    if not isinstance(content, dict):
        return {}

    # 1. 正文出现顺序（含没登记的键，用来定「谁先出现」）
    appearance: list[str] = []
    sections = content.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if not isinstance(section, dict):
                continue
            body = str(section.get("content") or "")
            for match in _CITE_MARK_RE.finditer(body):
                key = "K" + match.group(1)
                if key not in appearance:
                    appearance.append(key)

    # 2. 登记过的键才配拿到编号 —— 没有条目的编号，读者查不到
    registered: list[str] = []
    citations = content.get("citations")
    if isinstance(citations, list):
        for item in citations:
            if isinstance(item, dict):
                key = normalize_citation_key(item.get("key"))
                if key and key not in registered:
                    registered.append(key)
    registered_set = set(registered)

    # 3. 先按正文顺序，再把「登记了但正文没引用」的按登记顺序补在后面。
    #    不补的话它们在列表里没有编号，而列表是按编号排的 —— 会掉到队尾还得猜位置。
    order = [key for key in appearance if key in registered_set]
    order.extend(key for key in registered if key not in order)

    return {key: str(index) for index, key in enumerate(order, start=1)}


def renumber_citations(text: str, numbering: dict[str, str]) -> str:
    """把正文里的 `[K6]` 换成 `[1]`；未登记的键原样保留（理由见 `citation_numbering`）。"""
    if not text or not numbering:
        return text

    def replace(match: re.Match[str]) -> str:
        key = "K" + match.group(1)
        number = numbering.get(key)
        return f"[{number}]" if number else match.group(0)

    return _CITE_MARK_RE.sub(replace, text)


def render_extraction_cell(cell: object, numbering: dict[str, str] | None = None) -> str:
    """把一个单元格渲染成**给读者看的文字**（B4-1 / B4-2）。

    ## 为什么三种导出共用这一个函数

    Word、LaTeX、CSV 三处的说法必须一致。分开写的话，同一个格子会在
    Word 里叫「未写」、在 CSV 里叫「（空）」—— 而用户会把它们当成两份材料
    对照着看。同一条结论在这个仓库里只允许有一处定义（见 AGENTS「同一份文本」）。

    ## 四种非正常状态各有专门说法

    | 状态 | 导出的文字 | 为什么不能只留空 |
    |---|---|---|
    | `not_reported` | `未写` | 空单元格看不出是「原文没有」还是「导出漏了」 |
    | `cleared` | `已人工清空` | 与「原文未写」相反：这是人的判断 |
    | `edited` | `内容（人工修改）` | 不加标记会被当成模型抽的原话 |
    | `unsourced` | `内容（无来源）` | 它看起来最像正常内容，最需要提醒 |

    ## `numbering` 为什么是可选的

    导出时传进来，格子里的 `[K1]` 才会跟着正文一起变成 `[1]` ——
    表里的角标与正文是**同一套编号**，读者才能对上。不传时原样输出 `[K1]`，
    这是给「只想看单元格文字」的调用方（测试、诊断脚本）留的口子。
    """
    if not isinstance(cell, dict):
        return "未写"
    text = str(cell.get("text") or "").strip()
    status = str(cell.get("status") or "")
    if status == "cleared":
        return "已人工清空"
    if not text:
        return "未写"
    if status == "edited":
        return f"{text}（人工修改）"
    keys = [str(key) for key in (cell.get("keys") or []) if key]
    if keys:
        shown = [numbering.get(normalize_citation_key(key), key) if numbering else key for key in keys]
        return f"{text} [{']['.join(shown)}]"
    return f"{text}（无来源）"


def extraction_records(
    content: dict, numbering: dict[str, str] | None = None
) -> tuple[list[str], list[dict[str, str]]] | None:
    """把抽取表拍平成「维度列表 + 每行一份可渲染数据」，不可用就返回 None。

    ## 为什么导出也要带这张表

    抽取表是**主视图**。导出里没有它，等于「屏幕上看得到、交出去看不到」——
    而导师拿到的就是那份 Word。

    ## 返回结构而不是现成的字符串矩阵

    Word / LaTeX 只要「文献 + 维度」两列；CSV 还要年份、期刊、备注
    （在 Excel 里能排序、能筛）。返回结构化数据，各格式自己决定列。
    """
    table = content.get("extraction_table")
    if not isinstance(table, dict) or table.get("status") != "ok":
        return None
    dimensions = table.get("dimensions")
    rows = table.get("rows")
    if not isinstance(dimensions, list) or not dimensions or not isinstance(rows, list):
        return None

    dims = [str(item) for item in dimensions]
    records: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cells = row.get("cells")
        if not isinstance(cells, dict):
            cells = {}
        record = {
            "title": str(row.get("document_title") or "未命名文献"),
            "year": "" if row.get("year") is None else str(row.get("year")),
            "venue": str(row.get("venue") or ""),
            "note": str(row.get("note") or ""),
        }
        for dimension in dims:
            record[dimension] = render_extraction_cell(cells.get(dimension), numbering)
        records.append(record)
    return dims, records


def _extraction_rows(
    content: dict, numbering: dict[str, str] | None = None
) -> tuple[list[str], list[list[str]]] | None:
    """Word / LaTeX 用的「文献 + 维度」矩阵；CSV 走 `extraction_records`。"""
    parsed = extraction_records(content, numbering)
    if parsed is None:
        return None
    dims, records = parsed
    columns = ["文献", *dims]
    return columns, [[record["title"], *[record[dim] for dim in dims]] for record in records]




#: CSV 里以这些字符开头的单元格会被 Excel 当成公式。`=` 与 `@` 能触发函数，
#: `+` / `-` 会报 `#NAME?`，制表符与回车是老版本 Excel 的分隔符注入手法。
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

#: Excel 打开 UTF-8 CSV 时不认编码，除非文件开头有 BOM。中文 Windows 默认按
#: GBK 解码，没有 BOM 的 UTF-8 文件会整片乱码 —— 这是「导出功能看着正常、
#: 用户打开是问号」的典型形态。
CSV_BOM = "\ufeff"


def _csv_cell(value: str) -> str:
    """挡住「CSV 注入」：不让单元格内容被 Excel 当公式执行。

    ## 为什么要做

    单元格内容是**模型生成 + 用户可编辑**的，而综述在同一课题组内共享。
    一个标题或一句话以 `=` 开头（`=HYPERLINK(...)`、`=cmd|...`），
    在 Excel 里打开就是一次公式执行，轻则 `#NAME?`、重则弹 DDE 确认框。

    ## 为什么不能一律加前缀

    纯数字（`-0.5`、`+3.2`）是正常数据，加 `'` 会把它变成文本、丢掉可计算性。
    所以只处理「不是数字、又以公式引导符开头」的情况。

    ## 代价说明

    CSV 里的 `'` 是**字面前缀**（不像在 Excel 里手输时会被隐藏）。
    用户会看到 `'=xx`。这是有意的取舍：宁可多一个可见的引号，
    也不要在别人的电脑上执行一段没人读过的公式。
    """
    if not isinstance(value, str) or value == "":
        return ""
    if not value.startswith(_FORMULA_PREFIXES):
        return value
    # 纯数字（含科学计数、千分位之外的常见写法）保持原样
    try:
        float(value.replace(",", ""))
    except ValueError:
        return "'" + value
    return value


def to_extraction_csv(review) -> str:
    """把抽取表导出为 CSV（B4-3）。

    ## 三个「必须」

    1. **必须带 BOM**（`utf-8-sig`）：不带的话中文 Windows 的 Excel 按 GBK 解码，
       整片乱码 —— 而文件本身没有任何问题，用户只会说「导出坏了」；
    2. **必须 CRLF 换行**：老版本 Excel 对纯 LF 的兼容不稳（会有整行挤在一格的情况）；
    3. **必须 `csv` 模块转义**：内容里带逗号、引号、换行时手拼必然错位。

    ## 列

    `文献 / 年份 / 期刊 / <各维度> / 备注`。比界面多出年份、期刊、备注三列 ——
    Excel 里能排序、能筛，这是 CSV 相对截图的价值所在。

    单元格文字与 Word / LaTeX **完全一致**（`render_extraction_cell`），
    否则三份材料摆在一起会出现「同一个格子三种说法」。

    角标也跟着重编号（`[K1]` → `[1]`，与 Word 正文同一套）。CSV 里没有「引用来源」
    列表，看着像无处可查 —— 但它与 Word 是**配套导出**的，编号不一致才是真的查不到。

    没有可导出的抽取表时抛 `ApiError(422)` —— 导出一个只有表头的空文件
    比报错更糟：用户会以为「表里什么都没有」。
    """
    from app.core.errors import ApiError

    content = review.content if isinstance(review.content, dict) else {}
    parsed = extraction_records(content, citation_numbering(content))
    if parsed is None:
        raise ApiError(
            422,
            "EXTRACTION_TABLE_MISSING",
            "这份综述没有可导出的抽取表。它可能是在抽取表之前生成的，重新生成一份即可",
        )
    dims, records = parsed

    header = ["文献", "年份", "期刊", *dims, "备注"]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow([_csv_cell(item) for item in header])
    for record in records:
        line = [
            record["title"],
            record["year"],
            record["venue"],
            *[record[dim] for dim in dims],
            record["note"],
        ]
        writer.writerow([_csv_cell(item) for item in line])
    return CSV_BOM + buffer.getvalue()


def csv_filename(review) -> str:
    """导出文件名：`<标题>-抽取表-YYYYMMDD-HHMM.csv`。

    带时间戳是因为同一个人会反复导出（改了格子再导一次），
    同名文件在下载目录里会被浏览器改成 `(1)` —— 那份 `(1)` 到底是新是旧说不清。
    """
    from datetime import datetime

    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    # 文件系统不允许的字符统一换成下划线；中文可以留（RFC 5987 会编码）
    safe = "".join("_" if ch in '\\/:*?"<>|' else ch for ch in str(review.title or "抽取表"))
    return f"{safe[:60]}-抽取表-{stamp}.csv"


def to_latex(review) -> str:
    """生成可直接粘贴进论文的 LaTeX 片段（非完整可编译文档）。

    引用角标与 Word 一致重编号为 `[1]`（B4-6a）：同一份综述导出两份格式，
    一份 `[K6]` 一份 `[1]`，学生会以为哪份是旧的。
    """
    content = review.content if isinstance(review.content, dict) else {}
    numbering = citation_numbering(content)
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
            lines.append(_esc(renumber_citations(body, numbering)))
            lines.append("")

    extraction = _extraction_rows(content, numbering)
    if extraction is not None:
        columns, grid = extraction
        lines.append("\\subsection*{文献抽取表}")
        lines.append("\\begin{tabular}{" + "p{0.22\\linewidth}" * len(columns) + "}")
        lines.append("\\hline")
        lines.append(" & ".join(_esc(col) for col in columns) + r" \\")
        lines.append("\\hline")
        for line in grid:
            lines.append(" & ".join(_esc(value) for value in line) + r" \\")
        lines.append("\\hline")
        lines.append("\\end{tabular}")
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
                event = _esc(renumber_citations(str(item.get("event") or ""), numbering))
                prefix = f"{year}：" if year is not None else ""
                lines.append(f"  \\item {prefix}{event}")
        lines.append("\\end{itemize}")
        lines.append("")

    gaps = content.get("research_gaps")
    if isinstance(gaps, list) and gaps:
        lines.append("\\subsection*{研究空白}")
        lines.append("\\begin{itemize}")
        for gap in gaps:
            lines.append(f"  \\item {_esc(renumber_citations(str(gap), numbering))}")
        lines.append("\\end{itemize}")
        lines.append("")

    citations = content.get("citations")
    if isinstance(citations, list) and citations:
        lines.append("\\subsection*{引用来源}")
        lines.append("\\begin{itemize}")
        for item in _sorted_citations(citations, numbering):
            lines.append(f"  \\item {_esc(_citation_text(item, numbering))}")
        lines.append("\\end{itemize}")

    return "\n".join(lines)


def to_docx(review) -> bytes:
    """生成 .docx 字节流。

    引用角标重编号为 `[1]`（B4-6a）：`[K1]` 的 `K` 是系统内部登记号，
    交到导师手里的论文不该出现它。编号与「引用来源」列表、抽取表角标三处一致，
    列表本身也按新编号升序（理由见 `citation_numbering`）。
    """
    from docx import Document
    from docx.shared import Pt

    content = review.content if isinstance(review.content, dict) else {}
    numbering = citation_numbering(content)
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
                    document.add_paragraph(renumber_citations(text, numbering))

    extraction = _extraction_rows(content, numbering)
    if extraction is not None:
        columns, grid = extraction
        document.add_heading("文献抽取表", level=1)
        table_grid = document.add_table(rows=1, cols=len(columns))
        table_grid.style = "Table Grid"
        for index, column in enumerate(columns):
            cell = table_grid.rows[0].cells[index]
            cell.text = column
            for run in cell.paragraphs[0].runs:
                run.bold = True
        for line in grid:
            cells = table_grid.add_row().cells
            for index, value in enumerate(line):
                cells[index].text = value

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
                event = renumber_citations(str(item.get("event") or ""), numbering)
                document.add_paragraph(
                    f"{year}：{event}" if year is not None else event, style="List Bullet"
                )

    gaps = content.get("research_gaps")
    if isinstance(gaps, list) and gaps:
        document.add_heading("研究空白", level=1)
        for gap in gaps:
            # 空白条目里也带角标（「跨材料验证仍然缺失 [K4]」）——
            # 只换正文不换这里，Word 里会剩几个 [K4] 飘在研究空白一节
            document.add_paragraph(renumber_citations(str(gap), numbering), style="List Bullet")

    citations = content.get("citations")
    if isinstance(citations, list) and citations:
        document.add_heading("引用来源", level=1)
        for item in _sorted_citations(citations, numbering):
            document.add_paragraph(_citation_text(item, numbering), style="List Bullet")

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


def _sorted_citations(citations: list, numbering: dict[str, str]) -> list:
    """「引用来源」列表按新编号升序排（B4-6a）。

    ## 为什么必须排

    重编号后编号随正文出现顺序走（`K6 → 1`），而 `citations` 存的是登记顺序
    （`K1, K2, …`）。不排的话列表会从 `[8]` 开始，读者顺着正文读到的 `[1]`
    在文末要往下翻八行 —— 编号失去了作用。

    未登记的键（`numbering` 里没有）排在最后，保持它们原来的相对顺序。
    """
    indexed = []
    for position, item in enumerate(citations):
        key = normalize_citation_key(item.get("key")) if isinstance(item, dict) else ""
        number = numbering.get(key)
        # 没有编号的排最后：它们本来就查不到条目，不该插在有序区间里
        rank = int(number) if number and number.isdigit() else len(numbering) + position + 1
        indexed.append((rank, position, item))
    indexed.sort(key=lambda entry: (entry[0], entry[1]))
    return [entry[2] for entry in indexed]


def _citation_text(item: Any, numbering: dict[str, str] | None = None) -> str:
    """把引用条目渲染成一行可读文本，字段缺失时不出现 None。

    `numbering` 传了就显示新编号（`[1]`），否则显示原键（`[K1]`）——
    与正文用的是同一份映射，两处不会各说一套。
    """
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
        shown = numbering.get(normalize_citation_key(key), key) if numbering else key
        parts.append(f"[{shown}]")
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
