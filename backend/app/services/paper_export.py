"""论文草稿导出 Word（C05）。

## 为什么单独一个文件

`paper.py` 已经是生成与章节管理，导出只读草稿、不写库（除了一条审计），
职责分开后 `to_docx` 是纯字节生成函数，可以脱离数据库单测。
`review_export.py` 已是「导出独立成文件」的既有约定，沿用。

## 中文字体（这是本模块最容易错的地方）

python-docx 的 `font.name` **只管西文**（写进 `w:ascii` / `w:hAnsi`），
中文必须写 `w:eastAsia`，否则 Word 里中文会回退成默认字体。
本模块按 A 方案：正文宋体、标题黑体，两边都设。

`review_export.py` 里有同名的私有 `_set_east_asian`，这里**复制一份而不是 import**：
两个模块的字体策略可能分头演进，互相依赖会让改一处波及另一处。

## 与 review_export 的差异

- 综述的 content 是结构化 JSON，逐键容错；
- 论文的 content 是纯文本（`\\n` 分段），按空行切段即可，不需要容错分支。

## 空章不输出标题

`content` 为空的正文章跳过整章 —— 否则导出来是一串光秃秃的「3. 结果」标题，
看起来像导出成功但内容全丢，比明确报错更误导。
"""

from __future__ import annotations

import io
import logging
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import select

from app.core.errors import ApiError
from app.models.library_figure import LibraryFigure
from app.schemas.paper import PaperExportAvailability
from app.services import paper
from app.services.docx_blocks import parse_blocks
from app.services.docx_body import BodyWriter, MathReport
from app.services.rich_text import plain_chars

if TYPE_CHECKING:  # 仅类型检查用：运行期由 to_docx 内部 import，避免循环依赖
    from app.services.paper_template import PaperTemplate

logger = logging.getLogger(__name__)

DOCX_HOW_TO_FIX = '在 backend 目录执行：pip install "python-docx>=1.1,<2.0"'


def docx_available() -> tuple[bool, str]:
    """检测 python-docx 是否可用。返回 (是否可用, 缺失原因)。

    `import docx` 放在函数内：让「没装 docx」只在使用时报错，
    不影响应用启动，与 `achievement.pptx_available()` 同一思路。
    """
    try:
        import docx  # noqa: F401
    except ImportError:
        return False, "未安装 python-docx，无法生成 .docx 文件"
    return True, ""


def _set_east_asian(style, font_name: str) -> None:
    """给样式补东亚字体，否则中文在 Word 里不一定按 font.name 显示。"""
    from docx.oxml.ns import qn

    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), font_name)


def _configure_fonts(document, template: "PaperTemplate") -> None:
    """按模板设正文与标题字体。

    ## 三处容易漏（与模板参数无关，仍然要注意）

    1. `font.name` 与 `_set_east_asian` **都要设**。只设 font.name → 中文不生效；
       只设 eastAsia → 英文回退 Calibri，与中文不一致。
    2. `add_heading(level=0)` 用的是 `Title` 样式，不在 Heading 1/2/3 里，要单独设。
    3. Word 默认 Heading 是**主题蓝**，必须改成黑色，否则导出的标题是蓝的。

    ## 为什么行距与段后间距也在这里设

    它们挂在 `Normal` 样式上（不是逐个段落设）。好处是一处改、全文生效，
    而且用户在 Word 里继续写新段落时**继承的也是这个行距** ——
    逐段落设置的话，用户新敲的一段会回到默认单倍行距。
    """
    from docx.shared import Pt, RGBColor

    normal = document.styles["Normal"]
    normal.font.name = template.body_font_latin
    normal.font.size = Pt(template.body_size_pt)
    _set_east_asian(normal, template.body_font_cn)

    # 行距倍数：`line_spacing` 在 python-docx 里传 float 即「倍数」，
    # 传 Length 才是固定磅值（这里刻意用倍数）
    normal.paragraph_format.line_spacing = template.line_spacing
    normal.paragraph_format.space_after = Pt(template.space_after_pt)
    if template.first_line_indent_chars > 0:
        # 首行缩进用字符数 × 字号算磅值：直接写 `Cm(0.74)` 在字号变了之后会错位。
        # 中文排版说「缩进 2 字符」指的就是「缩进两个字宽」
        normal.paragraph_format.first_line_indent = Pt(
            template.first_line_indent_chars * template.body_size_pt
        )
    else:
        normal.paragraph_format.first_line_indent = Pt(0)

    # 标题：黑体。**三级都要设** ——
    # 论文里「2.1.1」这种三级标题很常见。只设 1/2 级的话，Heading 3 会落回
    # Word 默认（主题蓝 + Calibri），在一份全黑的稿子里跳出来。
    # 字号逐级递减：一级取模板值，二级 −1pt，三级再 −2pt，但不小于正文 +1pt。
    heading_sizes = (
        (1, template.heading_size_pt),
        (2, max(template.body_size_pt + 2, template.heading_size_pt - 1)),
        (3, max(template.body_size_pt + 1, template.heading_size_pt - 2)),
    )
    for level, size in heading_sizes:
        style = document.styles[f"Heading {level}"]
        style.font.name = template.heading_font_cn
        style.font.size = Pt(size)
        style.font.bold = True
        # 默认模板的 Heading 是主题蓝，改成纯黑
        style.font.color.rgb = RGBColor(0, 0, 0)
        _set_east_asian(style, template.heading_font_cn)
        style.paragraph_format.space_before = Pt(template.heading_space_before_pt)
        style.paragraph_format.space_after = Pt(template.heading_space_after_pt)


def _configure_page(document, template: "PaperTemplate") -> None:
    """页面尺寸、页边距、页眉页脚。

    ## 为什么页脚页码要写 XML field

    python-docx 没有「插入页码」的高层接口，页码在 OOXML 里是一个
    `PAGE` 域（`w:fldSimple`）。直接写文本 "1" 会变成写死的数字，
    翻页不变 —— 那种文件打印出来第二页还是「1」，比不加页码更糟。
    """
    from docx.shared import Mm, Pt

    section = document.sections[0]
    section.page_width = Mm(template.page_width_mm)
    section.page_height = Mm(template.page_height_mm)
    section.top_margin = Mm(template.margin_top_mm)
    section.bottom_margin = Mm(template.margin_bottom_mm)
    section.left_margin = Mm(template.margin_left_mm)
    section.right_margin = Mm(template.margin_right_mm)

    if template.header_text.strip() != "":
        header = section.header
        paragraph = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
        # 页眉字号不跟正文走：页眉固定小五（9pt），这是学术排版的惯例
        paragraph.text = template.header_text
        for run in paragraph.runs:
            run.font.size = Pt(9)

    if template.footer_page_number:
        footer = section.footer
        paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
        paragraph.alignment = 1  # 居中
        _append_page_field(paragraph)


def _append_page_field(paragraph) -> None:
    """在段落末尾插一个 `PAGE` 域（真正的页码，翻页会变）。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    # 域里要有一个占位 run，否则某些阅读器（WPS）显示空白
    inner_run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "1"
    inner_run.append(text)
    fld.append(inner_run)
    run._r.addnext(fld)  # noqa: SLF001 - python-docx 没有公开 API


def to_docx(
    draft,
    sections,
    template: "PaperTemplate | None" = None,
    *,
    figure_loader=None,
    report: MathReport | None = None,
) -> bytes:
    """生成 .docx 字节流。纯函数，不碰 DB。

    `template` 为 None 时按草稿自己的 `template_key` 取（B4-9），
    取不到则退回默认那套 —— 见 `paper_template.get_template`。

    `figure_loader` 是「按图库 id 取原图字节」的回调（B4-16c）。
    做成回调而不是直接查库，是为了让本函数保持**不碰 DB**（可以脱离
    session 单测）；API 层会传一个带权限校验的闭包进来。
    传 None 时只用正文里内嵌的降采样图。

    `report` 传一个 `MathReport` 进来，会把「公式走了哪一档」填进去。
    不传就丢 —— 单测里多数时候不关心这个。
    """
    from docx import Document
    from docx.shared import Pt, RGBColor

    from app.services import paper_template as tpl

    resolved = template if template is not None else tpl.get_template(
        getattr(draft, "template_key", None)
    )

    document = Document()
    _configure_fonts(document, resolved)
    _configure_page(document, resolved)

    document.add_heading(str(draft.title), level=0)  # Title 样式
    # Title 不在 Heading 1/2/3 里，需要单独设
    title_style = document.styles["Title"]
    title_style.font.name = resolved.title_font_cn
    title_style.font.size = Pt(resolved.title_size_pt)
    title_style.font.color.rgb = RGBColor(0, 0, 0)
    _set_east_asian(title_style, resolved.title_font_cn)

    # 标题与摘要之间不写「状态：drafting｜目标期刊：XX」这类内部字段（B4-13）。
    #
    # ## 为什么必须删
    #
    # 这个文件是**交给导师、投给期刊**的。`drafting` 是系统里的枚举值
    # （撰写中 / 内部审阅 / 已投稿 / 归档），读者不知道它是什么，只会觉得
    # 「这稿子还没写完就发给我了」。`目标期刊` 同理：写上等于告诉审稿人
    # 「我本来是投别家的」。这两句原来是给「自己看状态」用的，而状态在页面上
    # 一眼可见，不需要写进交付物。
    #
    # ## 那还要不要带元信息
    #
    # 要，但只带**作者视角有意义**的那些：题名（已有）、目标期刊改成可选的
    # 「投稿说明」段已由 `submission` 台账承担，这里不重复。正文里一律不带。
    #
    # 顺带解决了另一个问题：旧实现把这两项拼成一行，导出后 Word 里
    # 用「查找」能搜到 `drafting` —— 这成了验收 B4-13 的判据（搜不到才算过）。

    # 页眉里的 {title} 占位符在拿到标题之后才能替换。
    # 放在 `_configure_page` 里做的话它还不知道标题 —— 而 `_configure_page`
    # 在前面已经跑过了，所以这里补一次替换（只改文本，不动样式）
    if resolved.header_text.strip() != "":
        header_paragraph = document.sections[0].header.paragraphs[0]
        header_paragraph.text = resolved.header_text.replace("{title}", str(draft.title))
        for run in header_paragraph.runs:
            run.font.size = Pt(9)

    # 公式报告的初始值也要有：调用方没传时内部建一个，避免这里到处判 None
    math_report = report if report is not None else MathReport()
    # **一个 writer 走完全篇**：公式编号是全篇连续的（`(1)(2)…`），
    # 每章新建一个会让编号在每章开头回到 (1)
    writer = BodyWriter(document, report=math_report, figure_loader=figure_loader)

    for section in sections:
        body = str(section.content or "").strip()
        if not body:
            continue  # 空章不输出标题，避免一堆空标题
        document.add_heading(str(section.title or "未命名章节"), level=1)
        # 段落切分统一走 docx_blocks（B4-11 → B4-16c）：正文可能是纯文本
        # （`\n\n` 分段）也可能是 Tiptap 序列化的 HTML（`<p>` 分段）。
        # 原来按纯文本切，富文本里没有空行、整章会挤成一个巨型段落。
        #
        # B4-16c 把「取纯文本」升级成「保留结构」：表格、插图、公式、加粗
        # 都得带过去 —— 纯文本里这四样都已经不存在了（见 docx_blocks 的模块注释）。
        blocks = parse_blocks(
            section.content,
            per_line=section.section_kind == "references",
        )
        writer.write(blocks)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def export_availability(db, user, draft) -> PaperExportAvailability:
    """导出前自检：库装了没、正文有多少字。"""
    available, reason = docx_available()
    sections = paper.get_sections(db, draft.id)
    body_chars = sum(
        plain_chars(s.content) for s in sections if s.section_kind != "references"
    )
    return PaperExportAvailability(
        available=available,
        reason=reason,
        how_to_fix="" if available else DOCX_HOW_TO_FIX,
        section_count=len(sections),
        body_chars=body_chars,
    )


def _safe_filename(title: str) -> str:
    """去掉 Windows 文件系统非法字符。"""
    cleaned = "".join(ch for ch in str(title) if ch not in '\\/:*?"<>|').strip()
    return cleaned[:80] or "论文草稿"


def _figure_loader(db, user):
    """按图库 id 取原图字节（B4-16c）。取不到返回 None。

    ## 为什么正文里的图不够，还要回图库取

    B4-16a 插进正文的是**降采样到 900px** 的版本（版本历史每版存全文，
    原图会让单章到几 MB）。而 Word 是交付物，要按 300dpi 打印 ——
    900px 铺 17cm 只有 134dpi，印出来是糊的。

    所以 `data-fig-id` 在那里就是干这个的：导出时按 id 回图库取原图。
    **取不到不报错**（图被删了、不是本人的图）—— 退回正文里那张，
    总比整篇导出失败好。

    ## 为什么校验归属

    图库是**按用户隔离**的。只按 id 取会把别人的图塞进你的论文 —
    而 id 在 URL 里出现过，不算秘密。
    """
    from app.services import figure_library, storage

    def load(figure_id: str) -> bytes | None:
        try:
            key = uuid.UUID(str(figure_id))
        except (TypeError, ValueError):
            return None
        figure = db.scalar(
            select(LibraryFigure).where(
                LibraryFigure.id == key,
                LibraryFigure.owner_id == user.id,
            )
        )
        if figure is None:
            return None
        path = storage.resolve(figure.file_key)
        if not path.is_file():
            return None
        return path.read_bytes()

    return load


def build_docx_with_report(db, user, draft) -> tuple[bytes, str, MathReport]:
    """生成并返回 (字节, 文件名, 公式报告)。不可用或空正文时抛明确错误。

    报告是给用户的：他打开 Word 发现公式是图片，得知道「是本机没有 Office
    所以降级了」，而不是以为系统把公式搞坏了。
    """
    available, reason = docx_available()
    if not available:
        raise ApiError(
            503, "DOCX_NOT_INSTALLED", reason, {"how_to_fix": DOCX_HOW_TO_FIX}
        )

    sections = paper.get_sections(db, draft.id)
    if not any((s.content or "").strip() for s in sections):
        # 空文件让人误以为导成功了 —— 与 achievement.build_pptx 的口径一致
        raise ApiError(400, "PAPER_EMPTY", "这篇论文还没有任何正文内容，无法导出")

    report = MathReport()
    content = to_docx(
        draft, sections, figure_loader=_figure_loader(db, user), report=report
    )
    filename = f"{_safe_filename(draft.title)}_{datetime.now().strftime('%Y%m%d')}.docx"
    logger.info(
        "导出论文 Word：用户 %s，草稿 %s，%d 章，%s",
        user.id,
        draft.id,
        len(sections),
        report.summary(),
    )
    return content, filename, report


def build_docx(db, user, draft) -> tuple[bytes, str]:
    """生成并返回 (字节, 文件名)。只要字节的调用方用这个。"""
    content, filename, _report = build_docx_with_report(db, user, draft)
    return content, filename
