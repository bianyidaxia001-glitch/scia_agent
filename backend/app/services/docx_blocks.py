"""正文 HTML → 结构化块（B4-16c）。

## 为什么不能再用 `iter_blocks`（取纯文本）

B4-16c 要让 Word 里「表格有框线、图有图注、公式能编辑」，而这三样在
纯文本里**都已经不存在了**：

| 元素 | `iter_blocks` 之后 | 需要的信息 |
|---|---|---|
| 表格 | 一段用空格隔开的文字 | 行/列/合并、表头 |
| 插图 | 丢了（`<img>` 没有文本） | data URL 字节、宽高、图库 id |
| 公式 | 留下 `$$…$$` 源码 | 要送去 OMML 转换 |
| 加粗/斜体 | 丢了 | 用于恢复 run 级格式 |

所以这里做的是「保留结构的解析」，产物是 `Block` 列表，由 `docx_body`
负责写进 Word。

## 为什么这层用 lxml，而 `rich_text` 用正则

`rich_text` 只需**取文本**，30 行状态机够用，且它的注释明确说了不引
HTML 库。但这里要读**属性**（`colspan` / `src` / `data-fig-id`）与**嵌套结构**
（表格里的行、单元格里的段落、列表项里的子段落），正则拼不出来。

安全边界不变：lxml 只**读**这里的 HTML，不回写、不执行脚本。
`script` / `style` 元素直接丢弃（它们的文本不该出现在 Word 里）。

## 判据与前端保持一致

「是不是富文本」用 `rich_text.is_rich_html`（开头是不是块级标签）——
同一个判据，否则会出现「前端当纯文本转义、后端当 HTML 解析」的分叉。

公式的定界符规则与前端 `utils/paperMath.ts` 一致：
`$$` 优先、行内不跨行、首尾不能是空白（`$5 与 $6` 是金额）。
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
from dataclasses import dataclass, field

from app.services.rich_text import is_rich_html

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

# 段落样式：决定 Word 里用哪个 style
STYLE_BODY = "body"
STYLE_H1 = "h1"
STYLE_H2 = "h2"
STYLE_H3 = "h3"
STYLE_QUOTE = "quote"
STYLE_BULLET = "bullet"
STYLE_NUMBER = "number"
STYLE_CODE = "code"
# 图注：紧跟图片、以「图 N」开头的那一段。居中、小一号、不缩进
STYLE_CAPTION = "caption"


@dataclass
class Segment:
    """段落里的一个片段：一段带格式的文字，或者一条行内公式。"""

    # "text" 或 "math"
    kind: str = "text"
    text: str = ""
    tex: str = ""
    bold: bool = False
    italic: bool = False
    underline: bool = False
    superscript: bool = False
    subscript: bool = False
    code: bool = False


@dataclass
class ParagraphBlock:
    segments: list[Segment] = field(default_factory=list)
    style: str = STYLE_BODY

    @property
    def plain(self) -> str:
        return "".join(seg.text for seg in self.segments if seg.kind == "text")


@dataclass
class TableCell:
    # 单元格里可能有多个段落（Tiptap 的单元格里是 `<p>`）
    paragraphs: list[list[Segment]] = field(default_factory=list)
    colspan: int = 1
    rowspan: int = 1
    header: bool = False


@dataclass
class TableBlock:
    rows: list[list[TableCell]] = field(default_factory=list)
    # 有几行是表头（`<th>` 或在 `<thead>` 里）
    header_rows: int = 0


@dataclass
class ImageBlock:
    """一张插图。`data` 为 None 表示取不到字节（会退化成一行提示文字）。"""

    data: bytes | None = None
    alt: str = ""
    figure_id: str | None = None
    width_px: int = 0
    height_px: int = 0


@dataclass
class FormulaBlock:
    """独占一段的独立公式（要编号）。"""

    tex: str = ""


Block = ParagraphBlock | TableBlock | ImageBlock | FormulaBlock


# ---------------------------------------------------------------------------
# 公式与深度的共用判据
# ---------------------------------------------------------------------------

# 与前端 `MATH_PATTERN` 同构：`$$` 必须在左侧分支（否则 `$$x$$` 被拆成两个行内）
_MATH = re.compile(r"\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$")
_WHOLE_BLOCK = re.compile(r"^\s*\$\$([\s\S]+?)\$\$\s*$")

# data URL：`data:image/png;base64,xxxx`
_DATA_URL = re.compile(r"^data:image/([a-z0-9.+-]+);base64,(.+)$", re.IGNORECASE)


def split_math_text(text: str) -> list[Segment]:
    """把一段文字切成「普通文字 / 行内公式」片段。

    与前端 `splitMathText` 同一套判据（见模块注释）。**返回的 text 片段
    已合并相邻文字**，避免 Word 里生成一堆碎 run（拷到别处会带上一堆
    无意义的格式边界）。
    """
    pieces: list[Segment] = []
    source = str(text or "")
    if source == "":
        return pieces

    cursor = 0
    for match in _MATH.finditer(source):
        display_tex, inline_tex = match.group(1), match.group(2)
        # `re.Match` 没有 `.index` 属性（容易和字符串的 `index()` 混），
        # 起始位置用 `.start()`
        prev = source[match.start() - 1] if match.start() > 0 else ""
        if prev == "\\":
            continue  # `\$100` 是转义的美元
        inline_ok = (
            inline_tex is not None
            and inline_tex.strip() == inline_tex
            and inline_tex.strip() != ""
        )
        if display_tex is None and not inline_ok:
            continue  # `$5 与 $6`：首尾空白，当金额

        if match.start() > cursor:
            pieces.append(Segment(kind="text", text=source[cursor : match.start()]))
        pieces.append(
            Segment(kind="math", tex=(display_tex if display_tex is not None else inline_tex) or "")
        )
        cursor = match.end()

    if cursor < len(source):
        pieces.append(Segment(kind="text", text=source[cursor:]))
    return pieces


def _is_whole_block_formula(text: str) -> bool:
    return _WHOLE_BLOCK.match(text) is not None


# ---------------------------------------------------------------------------
# 内联遍历
# ---------------------------------------------------------------------------

# 只用来「跳过整棵子树」的标签
_SKIP_TAGS = {"script", "style", "head", "meta", "link", "title"}
# 行内格式：标签 → 给 run 打的标记
_FORMAT_TAGS = {
    "strong": "bold",
    "b": "bold",
    "em": "italic",
    "i": "italic",
    "u": "underline",
    "s": "strike",
    "del": "strike",
    "sup": "superscript",
    "sub": "subscript",
    "code": "code",
}


def _tag(element) -> str:
    tag = element.tag
    if not isinstance(tag, str):  # 注释 / 处理指令
        return ""
    return tag.lower()


def _walk_inline(element, flags: dict[str, bool], out: list[Segment]) -> None:
    """递归收集一个元素下的文字与公式，带上格式标记。"""
    tag = _tag(element)
    if tag in _SKIP_TAGS:
        return

    if tag == "br":
        # 软换行：Word 里用 `w:br`。这里用 `\n` 表示，写手时转成 add_break()
        out.append(Segment(kind="text", text="\n"))
        return
    if tag == "img":
        # 段落里的图（Tiptap 的块级 img 通常不在 p 里，但别处粘进来的可能在）。
        # 这里不处理 —— 由上层 `_image_from` 单独成块，段落里只剩占位。
        return

    local_flags = dict(flags)
    marker = _FORMAT_TAGS.get(tag)
    if marker is not None:
        local_flags[marker] = True

    if element.text:
        out.extend(_text_segments(element.text, local_flags))
    for child in element:
        _walk_inline(child, local_flags, out)
        if child.tail:
            out.extend(_text_segments(child.tail, local_flags))


def _text_segments(text: str, flags: dict[str, bool]) -> list[Segment]:
    """一段文字 → 片段，并把格式标记原样带过去。"""
    if text == "":
        return []
    segments = split_math_text(text)
    for segment in segments:
        if segment.kind == "text":
            segment.bold = flags.get("bold", False)
            segment.italic = flags.get("italic", False)
            segment.underline = flags.get("underline", False)
            segment.superscript = flags.get("superscript", False)
            segment.subscript = flags.get("subscript", False)
            segment.code = flags.get("code", False)
    return segments


def _merge_text(segments: list[Segment]) -> list[Segment]:
    """合并相邻的同格式文字片段（减少 Word 里的 run 数量）。"""
    merged: list[Segment] = []
    for segment in segments:
        if (
            segment.kind == "text"
            and merged
            and merged[-1].kind == "text"
            and _same_format(merged[-1], segment)
            and not merged[-1].text.endswith("\n")
        ):
            merged[-1].text += segment.text
            continue
        merged.append(segment)
    return [segment for segment in merged if segment.kind != "text" or segment.text != ""]


def _same_format(a: Segment, b: Segment) -> bool:
    return (
        a.bold == b.bold
        and a.italic == b.italic
        and a.underline == b.underline
        and a.superscript == b.superscript
        and a.subscript == b.subscript
        and a.code == b.code
    )


# ---------------------------------------------------------------------------
# 图片
# ---------------------------------------------------------------------------


def decode_data_url(src: str) -> tuple[bytes | None, str]:
    """data URL → (字节, mime 子类型)。失败返回 (None, "")。

    **只认 `data:image/*`**：正文里的 src 也可能是外链（白名单拦掉了，
    但老数据/手工导入可能带），外链不下载 —— 导出是离线操作，
    去拉一个第三方 URL 既慢又泄露「谁在什么时候导出了这份稿子」。
    """
    match = _DATA_URL.match(str(src or "").strip())
    if match is None:
        return None, ""
    subtype = match.group(1).lower()
    try:
        return base64.b64decode(match.group(2), validate=False), subtype
    except (binascii.Error, ValueError):
        return None, ""


def _image_from_element(element) -> ImageBlock:
    image = ImageBlock(
        alt=(element.get("alt") or "").strip(),
        figure_id=(element.get("data-fig-id") or "").strip() or None,
    )
    data, _subtype = decode_data_url(element.get("src") or "")
    image.data = data
    return image


def _png_size(data: bytes) -> tuple[int, int]:
    """PNG/JPEG 的像素尺寸。读不出来返回 (0, 0)。"""
    try:
        from PIL import Image
    except Exception:  # pragma: no cover - Pillow 是必装依赖
        return 0, 0
    try:
        import io as _io

        with Image.open(_io.BytesIO(data)) as image:
            return int(image.size[0]), int(image.size[1])
    except Exception:
        return 0, 0


# ---------------------------------------------------------------------------
# 块级遍历
# ---------------------------------------------------------------------------

_HEADINGS = {"h1": STYLE_H1, "h2": STYLE_H2, "h3": STYLE_H3}


def _paragraph_of(element, style: str = STYLE_BODY) -> ParagraphBlock:
    segments: list[Segment] = []
    _walk_inline(element, {}, segments)
    return ParagraphBlock(segments=_merge_text(segments), style=style)


def _span(element, name: str, fallback: int, cap: int) -> int:
    """读 colspan / rowspan。脏值（""、0、负数、字母）一律回落到 1。

    `min(..., cap)` 是防炸：一个 `rowspan="99999"` 会让 Word 里的表格
    撑出几百页 —— 而用户只看到「导出卡住了」。
    """
    raw = (element.get(name) or "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return fallback
    if value < 1:
        return fallback
    return min(value, cap)


def _cell_of(element) -> TableCell:
    cell = TableCell(
        colspan=_span(element, "colspan", 1, 50),
        rowspan=_span(element, "rowspan", 1, 200),
        header=_tag(element) == "th",
    )
    # 单元格内可能有多段 `<p>`；没有段落包裹时整格当一段
    inner_paragraphs = [child for child in element if _tag(child) == "p"]
    if inner_paragraphs:
        for child in inner_paragraphs:
            segments: list[Segment] = []
            _walk_inline(child, {}, segments)
            cell.paragraphs.append(_merge_text(segments))
    else:
        segments = []
        if element.text:
            segments.extend(_text_segments(element.text, {}))
        for child in element:
            _walk_inline(child, {}, segments)
            if child.tail:
                segments.extend(_text_segments(child.tail, {}))
        cell.paragraphs.append(_merge_text(segments))
    if not cell.paragraphs:
        cell.paragraphs = [[]]
    return cell


def _table_of(element) -> TableBlock:
    table = TableBlock()
    for row_element in element.iter():
        if _tag(row_element) != "tr":
            continue
        cells = [_cell_of(child) for child in row_element if _tag(child) in {"td", "th"}]
        if not cells:
            continue
        if all(cell.header for cell in cells):
            table.header_rows += 1
        table.rows.append(cells)
    return table


def _list_of(element, style: str) -> list[Block]:
    """`<ul>` / `<ol>` → 每个 `li` 一个带项目符号的段落。

    ## 为什么用 Word 的 List Bullet 样式而不是手打「• 」

    手打的符号不会悬挂缩进：换行的第二行顶到页边距，看起来像两段。
    Word 的内置列表样式自带缩进与编号续接。
    """
    blocks: list[Block] = []
    for item in element:
        if _tag(item) != "li":
            continue
        # li 里常有 `<p>`，取第一段（多段的 li 很少见，第二段当续段）
        paragraphs = [child for child in item if _tag(child) == "p"]
        if paragraphs:
            for index, child in enumerate(paragraphs):
                block = _paragraph_of(child, style if index == 0 else STYLE_BODY)
                blocks.append(block)
        else:
            blocks.append(_paragraph_of(item, style))
    return blocks


def parse_blocks(content: str | None, *, per_line: bool = False) -> list[Block]:
    """正文 → 结构块。纯文本与富文本都吃。

    纯文本路径不解析任何标签（`p < 0.05` 必须原样保留）。

    `per_line=True` 用于**参考文献章**：每行一条 `[n] …`，按空行切会把
    一整串参考文献挤成一段（行距全乱）。这条口径与 `rich_text.iter_blocks` 一致。

    参考文献章还会**把公式降级成文字**：文献条目标题里的 `$` 是普通字符
    （价格、通配符），当成公式去渲会得到莫名其妙的结果，而且条目本身
    要逐字保留（GB/T 7714 的标点不能动）。
    """
    raw = str(content or "")
    if raw.strip() == "":
        return []

    if not is_rich_html(raw):
        return _plain_blocks(raw, per_line=per_line)

    from lxml import html as lxml_html

    try:
        root = lxml_html.fragment_fromstring(raw, create_parent="div")
    except Exception as error:  # 极端畸形输入
        logger.warning("正文解析失败，退化为纯文本：%s", error)
        return _plain_blocks(raw, per_line=per_line)

    blocks = _blocks_of(root)
    return _demote_math(blocks) if per_line else blocks


def _demote_math(blocks: list[Block]) -> list[Block]:
    """把公式片段还原成带定界符的文字（参考文献章用）。"""
    for block in blocks:
        if not isinstance(block, ParagraphBlock):
            continue
        restored: list[Segment] = []
        for segment in block.segments:
            if segment.kind == "math":
                restored.append(Segment(kind="text", text=f"${segment.tex}$"))
            else:
                restored.append(segment)
        block.segments = _merge_text(restored)
    return blocks


def _plain_blocks(raw: str, *, per_line: bool = False) -> list[Block]:
    """纯文本：`\\n\\n` 分段、段内 `\\n` 换行。

    `per_line=True`（参考文献）时逐行成段 —— 与 `rich_text.iter_blocks` 同口径。
    """
    blocks: list[Block] = []
    chunks = raw.strip().splitlines() if per_line else re.split(r"\n{2,}", raw.strip())
    for chunk in chunks:
        text = chunk.strip()
        if text == "":
            continue
        if not per_line and _is_whole_block_formula(text):
            matched = _WHOLE_BLOCK.match(text)
            blocks.append(FormulaBlock(tex=(matched.group(1) if matched else "").strip()))
            continue
        segments: list[Segment] = []
        for index, line in enumerate(text.split("\n")):
            if index > 0:
                segments.append(Segment(kind="text", text="\n"))
            segments.extend(split_math_text(line))
        blocks.append(ParagraphBlock(segments=_merge_text(segments)))
    return blocks


def _blocks_of(root) -> list[Block]:
    blocks: list[Block] = []
    pending_image: ImageBlock | None = None

    for element in root:
        tag = _tag(element)
        if tag == "" or tag in _SKIP_TAGS:
            continue

        # 顶层裸 `<img>`（Tiptap 的块级图）
        if tag == "img":
            image = _image_from_element(element)
            width, height = _png_size(image.data) if image.data else (0, 0)
            image.width_px, image.height_px = width, height
            blocks.append(image)
            pending_image = image
            continue

        if tag in _HEADINGS:
            blocks.append(_paragraph_of(element, _HEADINGS[tag]))
            pending_image = None
            continue

        if tag == "p":
            # 段落里只有一张图（手工写的 `<p><img></p>`）→ 当图块
            images = [child for child in element if _tag(child) == "img"]
            text_only = (element.text or "").strip() == "" and all(
                _tag(child) in {"img", "br"} and (child.tail or "").strip() == ""
                for child in element
            )
            if len(images) == 1 and text_only:
                image = _image_from_element(images[0])
                width, height = _png_size(image.data) if image.data else (0, 0)
                image.width_px, image.height_px = width, height
                blocks.append(image)
                pending_image = image
                continue

            # 整段只有一条 `$$…$$` → 独立公式（要编号）。
            #
            # 判据用**整段纯文本**（`itertext` 拼起来）而不是「切出来的片段」：
            # `split_math_text("$$E=mc^2$$")` 会直接产出**一个 math 片段**，
            # 于是 `segments[0].kind == "math"` —— 早期版本按 `kind == "text"` 判，
            # 所有独立公式都被当成「行内公式」渲进段落（没有编号、没有居中，
            # 而且不报错）。验收脚本里数 oMath 能过，数「编号 (1)」就全红。
            whole_text = "".join(element.itertext()).strip()
            if _is_whole_block_formula(whole_text) and not any(
                _tag(child) == "img" for child in element
            ):
                number = _WHOLE_BLOCK.match(whole_text)
                blocks.append(FormulaBlock(tex=(number.group(1) if number else "").strip()))
                pending_image = None
                continue

            block = _paragraph_of(element, STYLE_BODY)
            if block.segments:
                # 紧跟图片的那一段，如果以「图 N」开头，当图注（居中、小字）
                if pending_image is not None and re.match(r"^\s*图\s*\d+", block.plain):
                    block.style = STYLE_CAPTION
                blocks.append(block)
            pending_image = None
            continue

        if tag == "table":
            blocks.append(_table_of(element))
            pending_image = None
            continue

        if tag == "ul":
            blocks.extend(_list_of(element, STYLE_BULLET))
            pending_image = None
            continue

        if tag == "ol":
            blocks.extend(_list_of(element, STYLE_NUMBER))
            pending_image = None
            continue

        if tag == "blockquote":
            blocks.append(_paragraph_of(element, STYLE_QUOTE))
            pending_image = None
            continue

        if tag == "pre":
            blocks.append(_paragraph_of(element, STYLE_CODE))
            pending_image = None
            continue

        if tag == "hr":
            # Word 里没有「水平线」原语，用一条空段落近似（上下各留白）
            blocks.append(ParagraphBlock(segments=[], style=STYLE_BODY))
            pending_image = None
            continue

        # 其它容器（div / figure）：递归进去，别丢内容
        blocks.extend(_blocks_of(element))
        pending_image = None

    return blocks

