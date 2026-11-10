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
from datetime import datetime

from app.core.errors import ApiError
from app.schemas.paper import PaperExportAvailability
from app.services import paper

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


def _configure_fonts(document) -> None:
    """正文宋体、标题黑体。这是 A 方案，不要改成西文 Times New Roman。

    三处容易漏：
    1. `font.name` 与 `_set_east_asian` **都要设**。只设 font.name → 中文不生效；
       只设 eastAsia → 英文标题回退 Calibri，与中文标题不一致。
    2. `add_heading(level=0)` 用的是 `Title` 样式，不在 Heading 1/2/3 里，要单独设。
    3. Word 默认 Heading 是**主题蓝**，必须改成黑色，否则导出的标题是蓝的。
    """
    from docx.shared import Pt, RGBColor

    # 正文：宋体 + 五号（10.5pt），中文论文的标准排版
    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"  # 西文与数字
    normal.font.size = Pt(10.5)
    _set_east_asian(normal, "宋体")

    # 标题：黑体
    for level, size in ((1, 15), (2, 14), (3, 12)):
        style = document.styles[f"Heading {level}"]
        style.font.name = "黑体"
        style.font.size = Pt(size)
        style.font.bold = True
        # 默认模板的 Heading 是主题蓝，改成纯黑
        style.font.color.rgb = RGBColor(0, 0, 0)
        _set_east_asian(style, "黑体")


def to_docx(draft, sections) -> bytes:
    """生成 .docx 字节流。纯函数，不碰 DB。"""
    from docx import Document
    from docx.shared import RGBColor

    document = Document()
    _configure_fonts(document)

    document.add_heading(str(draft.title), level=0)  # Title 样式
    # Title 不在 Heading 1/2/3 里，需要单独设
    title_style = document.styles["Title"]
    title_style.font.name = "黑体"
    title_style.font.color.rgb = RGBColor(0, 0, 0)
    _set_east_asian(title_style, "黑体")

    meta_parts = [f"状态：{draft.status}"]
    if draft.target_venue:
        meta_parts.append(f"目标期刊：{draft.target_venue}")
    document.add_paragraph("｜".join(meta_parts))

    for section in sections:
        body = str(section.content or "").strip()
        if not body:
            continue  # 空章不输出标题，避免一堆空标题
        document.add_heading(str(section.title or "未命名章节"), level=1)
        if section.section_kind == "references":
            # 参考文献逐行一条，每条自带 [n] 前缀，不能按空行切段
            for line in body.splitlines():
                if line.strip():
                    document.add_paragraph(line.strip())
        else:
            for paragraph in body.split("\n\n"):
                text = paragraph.strip()
                if text:
                    document.add_paragraph(text)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def export_availability(db, user, draft) -> PaperExportAvailability:
    """导出前自检：库装了没、正文有多少字。"""
    available, reason = docx_available()
    sections = paper.get_sections(db, draft.id)
    body_chars = sum(
        len(s.content or "") for s in sections if s.section_kind != "references"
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


def build_docx(db, user, draft) -> tuple[bytes, str]:
    """生成并返回 (字节, 文件名)。不可用或空正文时抛明确错误。"""
    available, reason = docx_available()
    if not available:
        raise ApiError(
            503, "DOCX_NOT_INSTALLED", reason, {"how_to_fix": DOCX_HOW_TO_FIX}
        )

    sections = paper.get_sections(db, draft.id)
    if not any((s.content or "").strip() for s in sections):
        # 空文件让人误以为导成功了 —— 与 achievement.build_pptx 的口径一致
        raise ApiError(400, "PAPER_EMPTY", "这篇论文还没有任何正文内容，无法导出")

    content = to_docx(draft, sections)
    filename = f"{_safe_filename(draft.title)}_{datetime.now().strftime('%Y%m%d')}.docx"
    logger.info(
        "导出论文 Word：用户 %s，草稿 %s，%d 章", user.id, draft.id, len(sections)
    )
    return content, filename
