"""按大纲制作 PPT（D6）。

## 与「导出组会 PPT」的区别

| | 导出组会 PPT（已有） | 制作 PPT（本模块） |
|---|---|---|
| 输入 | 成果看板里的现成条目 | **用户手写的大纲** |
| 结构 | 一条成果一页 | 一节一页，节内条目自动分行 |
| 用途 | 组会汇报 | 开题/答辩/课程报告，内容还没进看板时用 |

两者都产出 .pptx，但**不能合成一个入口**：导出要求「有成果」，制作不要求；
混在一起会让用户在「我什么都没有」时点导出、拿到 400。

## 为什么复用 achievement.py 的排版函数

`_cover` / `_rect` / `_textbox` / `_add_para` / `_footer` 已经把
配色、字号、页边距调好了（16:9 / 1.55 英寸边距 / 五种灰度）。
重写一套必然和组会 PPT 长得不一样 —— 同一份材料两次导出风格不同，
比丑更糟。

## 大纲解析的边界

用户填的是**纯文本**，两种写法都接受：

```
一、研究背景
- 票据市场统一是准自然实验
- 现有文献忽略了信息披露质量

二、研究方法
- DID，处理组为受政策影响企业
```

也接受不带序号的：

```
研究背景
票据市场统一是准自然实验
现有文献忽略了信息披露质量
```

判定规则：**行首有序号（一、/ 1. / #）或是空行分隔的短语 → 当作节标题；
以 - / • / * 开头 → 当作条目**。识别不出来的行一律当条目，
宁可多一个条目，也不要把正文误判成标题（那会生成一堆一页一行的 PPT）。
"""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field

from app.core.errors import ApiError

logger = logging.getLogger(__name__)

#: 一节最多放多少条，多的挪到续页。8 条以上一页就挤了。
_MAX_BULLETS_PER_SLIDE = 8

#: 单条文字上限。PPT 不是文档，一条超过 90 字就读不过来。
_MAX_BULLET_CHARS = 90

#: 节数上限。超过这个数说明用户不是在写大纲，是在贴论文。
_MAX_SECTIONS = 40

#: 结论页最多放几条。任务书要求 2–4 条，多了读不完。
_MAX_CONCLUSION_BULLETS = 4
#: 结论页最少几条才生成。只有 1 条的节更像正文，不是收尾。
_MIN_CONCLUSION_BULLETS = 2

#: PPT 字号常量表（pt）。原先散落在各函数里的硬编码
#: 42/32/28/17/16/14/13 全部收敛于此，改一处全处变。
_FONT_SIZE = {
    "cover_title": 42,       # 封面主标题
    "cover_subtitle": 17,    # 封面副标题
    "cover_meta": 14,        # 封面 作者 / 日期 / 节数
    "page_title": 32,        # 目录 / 图表清单 / 结论 页标题
    "toc_seq": 13,           # 目录序号
    "toc_item": 14,          # 目录节名
    "section_title": 28,     # 正文页节标题
    "bullet_large": 16,      # 正文页条目（≤5 条，宽松）
    "bullet_small": 14,      # 正文页条目（>5 条，压缩）
    "conclusion_item": 18,   # 结论页条目（收尾，比正文略大）
}

#: 图注匹配：条目以「图」开头、后跟阿拉伯或中文数字。
#: 只认「图1」「图 2」「图一」这类，不认「图层」「图片说明」。
_FIGURE_PATTERN = re.compile(r"^图\s*[\d一二三四五六七八九十百]+")

#: 结论来源节的标题关键词。命中任一即视为显式结论节。
_CONCLUSION_TITLES = ("结论", "总结", "结语", "小结")

# 节标题的三种写法：中文序号 / 阿拉伯序号 / markdown 井号
_HEADING_PATTERNS = (
    re.compile(r"^\s*(?:[一二三四五六七八九十]+)\s*[、.．]\s*(?P<t>.+)$"),
    re.compile(r"^\s*\d+\s*[、.．)]\s*(?P<t>.+)$"),
    re.compile(r"^\s*#{1,4}\s*(?P<t>.+)$"),
)
# 条目写法
_BULLET_PATTERN = re.compile(r"^\s*[-•*·]\s*(?P<t>.+)$")


@dataclass(slots=True)
class Section:
    """PPT 里的一节。"""

    title: str
    bullets: list[str] = field(default_factory=list)


def parse_outline(text: str) -> list[Section]:
    """把纯文本大纲解析成节列表。

    解析失败时抛 400 并说明**具体哪一行**看不懂 —— 只说「格式不对」，
    用户改十遍也改不对。
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        raise ApiError(400, "OUTLINE_EMPTY", "大纲是空的，先写点内容再生成")

    sections: list[Section] = []
    # 待归属的标题。看到标题时**不立刻建节**——它的条目还没出现。
    # 先记下来，等第一条条目或下一个标题到来时才落定：
    #   · 条目来了 → 用这些条目建节
    #   · 下一个标题来了 → 说明上一节是空的，建一个带占位符的节
    # 直接 append 空节会让条目错位到下一节（第一版就是这么错的，
    # 实测「研究背景」变空、「研究方法」抢走了它的两条）。
    pending_heading: str | None = None
    pending_bullets: list[str] = []

    def _flush(force_placeholder: bool) -> None:
        nonlocal pending_heading, pending_bullets
        if pending_heading is None and not pending_bullets:
            return
        title = pending_heading or "补充说明"
        sections.append(
            Section(
                title=title,
                bullets=pending_bullets or (["（本节待补充）"] if force_placeholder else []),
            )
        )
        pending_heading = None
        pending_bullets = []

    for stripped in (line.strip() for line in raw.split("\n")):
        if not stripped:
            continue

        bullet = _BULLET_PATTERN.match(stripped)
        if bullet:
            item = bullet.group("t").strip()
            if item:
                pending_bullets.append(item)
            continue

        heading = None
        for pattern in _HEADING_PATTERNS:
            match = pattern.match(stripped)
            if match:
                heading = match.group("t").strip()
                break

        if heading:
            # 换标题前先把上一节落定（它可能一条条目都没有）
            _flush(force_placeholder=True)
            pending_heading = heading
            if len(sections) >= _MAX_SECTIONS:
                raise ApiError(
                    400,
                    "OUTLINE_TOO_LONG",
                    f"大纲节数超过 {_MAX_SECTIONS} 节，PPT 不是文档，建议拆成两份",
                )
            continue

        # 既不是标题也不是条目：短句在「还没有标题、也还没有条目」时当标题，
        # 其余一律当条目。阈值 18 字是按「标题读一眼就懂、正文要读完」定的。
        if len(stripped) <= 18 and pending_heading is None and not pending_bullets:
            pending_heading = stripped
        else:
            pending_bullets.append(stripped)

    _flush(force_placeholder=True)

    if not sections:
        raise ApiError(400, "OUTLINE_EMPTY", "大纲里没有可用的内容")

    # 一条都没的节补一句占位，避免生成一张空页
    for section in sections:
        if not section.bullets:
            section.bullets = ["（本节待补充）"]

    return sections


def build_outline_pptx(
    *,
    title: str,
    subtitle: str | None,
    author: str | None,
    outline: str,
) -> tuple[bytes, str]:
    """按大纲生成 .pptx，返回 (字节流, 文件名)。"""
    available, reason = pptx_available()
    if not available:
        raise ApiError(
            503,
            "PPTX_NOT_INSTALLED",
            reason,
            {"how_to_fix": 'pip install "python-pptx>=1.0,<2.0"'},
        )

    sections = parse_outline(outline)

    from datetime import datetime

    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    prs.slide_width = Inches(_W)
    prs.slide_height = Inches(_H)

    # 封面复用组会 PPT 的那一套，保证两份产物风格一致。
    # 这里构造一个轻量对象而不是 PptExportRequest：那个 schema 还带
    # kinds / only_include_in_ppt 这些与本功能无关的字段。
    _outline_cover(prs, title=title, subtitle=subtitle, author=author, section_count=len(sections))

    # 目录页：超过 4 节才有意义。3 节以内一眼看得完，加目录反而多一页。
    if len(sections) >= 4:
        _toc_slide(prs, sections)

    # 预计算图表清单页与结论页：能不能生成、结论接管哪一节。
    # 这两页是「正文后」的收尾页，必须在算 total 之前定下来，
    # 否则页脚「页 / 总页」会算错。
    figures = _collect_figures(sections)
    conclusion_section, conclusion_bullets = _find_conclusion(sections)
    # 被结论页接管的节不再单独出正文页 —— 否则同一批条目出现两次。
    body_sections = [s for s in sections if s is not conclusion_section]

    front_count = len(prs.slides._sldIdLst)  # 封面（+ 目录）
    body_pages = sum(_slide_count_for(s) for s in body_sections)
    extra_pages = (1 if figures else 0) + (1 if conclusion_bullets else 0)
    total = front_count + body_pages + extra_pages
    page = front_count

    for section in body_sections:
        chunks = _split_bullets(section.bullets)
        for index, chunk in enumerate(chunks):
            page += 1
            suffix = f"（{index + 1}/{len(chunks)}）" if len(chunks) > 1 else ""
            _section_slide(prs, section.title + suffix, chunk, index, page, total)

    # 图表清单页：正文后、结论前。没有图注就跳过，不留空白页。
    if figures:
        page += 1
        _figure_list_slide(prs, figures, page, total)

    # 结论页：末页固定版式。取不到合适数量的结论条目就跳过。
    if conclusion_bullets:
        page += 1
        _conclusion_slide(prs, conclusion_bullets, page, total)

    buffer = io.BytesIO()
    prs.save(buffer)
    buffer.seek(0)

    safe = "".join(ch for ch in (title or "汇报") if ch not in '\\/:*?"<>|').strip()
    filename = f"{safe}_{datetime.now().strftime('%Y%m%d')}.pptx"
    logger.info(
        "按大纲制作 PPT：%d 节 / %d 页", len(sections), len(prs.slides._sldIdLst)
    )
    return buffer.getvalue(), filename


def _slide_count_for(section: Section) -> int:
    """某一节会占几页（条目多要续页）。"""
    return max(1, (len(section.bullets) + _MAX_BULLETS_PER_SLIDE - 1) // _MAX_BULLETS_PER_SLIDE)


def _split_bullets(bullets: list[str]) -> list[list[str]]:
    """按每页上限切分条目。"""
    if not bullets:
        return [[]]
    return [
        bullets[i : i + _MAX_BULLETS_PER_SLIDE]
        for i in range(0, len(bullets), _MAX_BULLETS_PER_SLIDE)
    ]


def _outline_cover(prs, *, title: str, subtitle: str | None, author: str | None, section_count: int) -> None:
    """封面：左侧色带 + 标题 + 副标题 + 作者/日期/节数。"""
    from datetime import datetime

    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _rect(slide, 0, 0, 0.28, _H, _C_PRIMARY)

    _, tf = _textbox(slide, 1.15, 2.05, 10.6, 1.5)
    _add_para(tf, title or "科研进展汇报", size=_FONT_SIZE["cover_title"], bold=True, color=_C_INK, first=True, line=1.2)

    if subtitle:
        _, tfs = _textbox(slide, 1.15, 3.35, 10.6, 0.6)
        _add_para(tfs, subtitle, size=_FONT_SIZE["cover_subtitle"], color=_C_MUTED, first=True)

    _rect(slide, 1.15, 4.5, 1.1, 0.045, _C_PRIMARY)

    parts = []
    if author:
        parts.append(author)
    parts.append(f"共 {section_count} 节")
    parts.append(datetime.now().strftime("%Y-%m-%d"))
    _, tfm = _textbox(slide, 1.15, 4.85, 10.6, 0.4)
    _add_para(tfm, "　·　".join(parts), size=_FONT_SIZE["cover_meta"], color=_C_FAINT, first=True)


def _toc_slide(prs, sections: list[Section]) -> None:
    """目录页：两列铺开，每项带序号。"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _rect(slide, 0, 0, 0.28, _H, _C_PRIMARY)

    _, tf = _textbox(slide, 0.78, 0.55, 11, 0.9)
    _add_para(tf, "目录", size=_FONT_SIZE["page_title"], bold=True, color=_C_INK, first=True)
    _rect(slide, 0.78, 1.5, 0.9, 0.045, _C_PRIMARY)

    # 两列：左列前一半，右列后一半。单列铺 10 节会挤出页面。
    half = (len(sections) + 1) // 2
    for column, group in enumerate((sections[:half], sections[half:])):
        x = 0.78 + column * 6.05
        y = 1.95
        for offset, section in enumerate(group):
            seq = offset + 1 + (0 if column == 0 else half)
            _, tfn = _textbox(slide, x, y, 0.5, 0.4)
            _add_para(tfn, f"{seq:02d}", size=_FONT_SIZE["toc_seq"], bold=True, color=_C_PRIMARY, first=True)
            _, tft = _textbox(slide, x + 0.48, y, 5.0, 0.4)
            _add_para(tft, _clip_text(section.title, 26), size=_FONT_SIZE["toc_item"], color=_C_INK, first=True)
            y += 0.62


def _section_slide(prs, heading: str, bullets: list[str], chunk_index: int, page: int, total: int) -> None:
    """一节一页：标题 + 条目列表（带序号点）。"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _rect(slide, 0, 0, 0.28, _H, _C_PRIMARY)

    _, tf = _textbox(slide, 0.78, 0.55, 11.4, 0.9)
    _add_para(tf, _clip_text(heading, 40), size=_FONT_SIZE["section_title"], bold=True, color=_C_INK, first=True, line=1.25)
    _rect(slide, 0.78, 1.5, 0.9, 0.045, _C_PRIMARY)

    y = 1.95
    # 条目多时压缩行高，保证 8 条也塞得进 7.5 英寸高度
    step = 0.62 if len(bullets) <= 5 else 0.5
    size = _FONT_SIZE["bullet_large"] if len(bullets) <= 5 else _FONT_SIZE["bullet_small"]

    for bullet in bullets:
        _rect(slide, 0.82, y + 0.14, 0.075, 0.075, _C_PRIMARY, radius=True)
        _, tfb = _textbox(slide, 1.08, y, 11.1, step)
        _add_para(
            tfb,
            _clip_text(bullet, _MAX_BULLET_CHARS),
            size=size,
            color=_C_INK if len(bullets) <= 5 else _C_MUTED,
            first=True,
            line=1.5,
        )
        y += step

    _footer(slide, page, total)


def _collect_figures(sections: list[Section]) -> list[str]:
    """从所有条目里抽出以「图X」开头的图注，按出现顺序汇总。

    第一版只做**文本列表**，不取真插图 —— 接口拿不到图文件，
    硬塞占位框只会让用户看到一堆空图，不如干净地列出图注。
    原条目仍在正文页里保留：图注也是正文的一部分，不该被抽走。
    """
    figures: list[str] = []
    for section in sections:
        for bullet in section.bullets:
            if _FIGURE_PATTERN.match(bullet):
                figures.append(bullet)
    return figures


def _find_conclusion(sections: list[Section]) -> tuple[Section | None, list[str]]:
    """找结论来源节与结论条目。

    返回 ``(conclusion_section | None, conclusion_bullets)``。
    不满足条件时返回 ``(None, [])`` —— 此时该节正常进正文，不加结论页。

    选取顺序：
    1. 标题含「结论/总结/结语/小结」的第一个节（显式结论节）；
    2. 没有则取最后一节（隐式兜底）。

    生成条件（同时满足才生成结论页）：
    · 节数 ≥ 2：单节大纲谈不上「总结」，那一节就是全部正文；
    · 结论来源节条目数在 2–4 之间：任务书要求放 2–4 条，
      多于 4 说明它是正文节不是结论、硬抽会丢内容；少于 2 撑不起收尾页。

    满足条件时该节**不再单独出正文页**（由调用方据返回的 section 排除），
    避免同一批条目在正文页和结论页各出现一次。
    """
    if len(sections) < 2:
        return None, []

    source: Section | None = None
    for section in sections:
        if any(kw in section.title for kw in _CONCLUSION_TITLES):
            source = section
            break
    if source is None:
        source = sections[-1]

    bullets = source.bullets
    if not (_MIN_CONCLUSION_BULLETS <= len(bullets) <= _MAX_CONCLUSION_BULLETS):
        return None, []

    return source, list(bullets)


def _figure_list_slide(prs, figures: list[str], page: int, total: int) -> None:
    """图表清单页：把所有图注列成一页，方便答辩时对照。

    版式与正文页一致（同字号同布局），只把标题换成「图表清单」。
    条目多于 5 条时压缩行高 —— 复用正文页的挤排策略。
    """
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _rect(slide, 0, 0, 0.28, _H, _C_PRIMARY)

    _, tf = _textbox(slide, 0.78, 0.55, 11.4, 0.9)
    _add_para(
        tf,
        "图表清单",
        size=_FONT_SIZE["page_title"],
        bold=True,
        color=_C_INK,
        first=True,
        line=1.25,
    )
    _rect(slide, 0.78, 1.5, 0.9, 0.045, _C_PRIMARY)

    y = 1.95
    step = 0.62 if len(figures) <= 5 else 0.5
    size = _FONT_SIZE["bullet_large"] if len(figures) <= 5 else _FONT_SIZE["bullet_small"]

    for figure in figures:
        _rect(slide, 0.82, y + 0.14, 0.075, 0.075, _C_PRIMARY, radius=True)
        _, tff = _textbox(slide, 1.08, y, 11.1, step)
        _add_para(
            tff,
            _clip_text(figure, _MAX_BULLET_CHARS),
            size=size,
            color=_C_INK,
            first=True,
            line=1.5,
        )
        y += step

    _footer(slide, page, total)


def _conclusion_slide(prs, bullets: list[str], page: int, total: int) -> None:
    """结论页：末页固定版式，2–4 条结论。

    比正文页更疏朗：字号大一档（18pt）、行距更宽，体现「收尾重点」。
    左侧仍带主色带，与全册风格统一。
    """
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _rect(slide, 0, 0, 0.28, _H, _C_PRIMARY)

    _, tf = _textbox(slide, 0.78, 0.55, 11.4, 0.9)
    _add_para(
        tf,
        "结论",
        size=_FONT_SIZE["page_title"],
        bold=True,
        color=_C_INK,
        first=True,
        line=1.25,
    )
    _rect(slide, 0.78, 1.5, 0.9, 0.045, _C_PRIMARY)

    y = 2.1
    for bullet in bullets:
        _rect(slide, 0.82, y + 0.16, 0.09, 0.09, _C_PRIMARY, radius=True)
        _, tfb = _textbox(slide, 1.12, y, 11.0, 0.7)
        _add_para(
            tfb,
            _clip_text(bullet, _MAX_BULLET_CHARS),
            size=_FONT_SIZE["conclusion_item"],
            color=_C_INK,
            first=True,
            line=1.5,
        )
        y += 0.85

    _footer(slide, page, total)


# 排版常量与函数从 achievement.py 借；放在文件末尾导入，
# 避免与 achievement 的模块级常量定义顺序打架。
from app.services.achievement import (  # noqa: E402
    _C_FAINT,
    _C_INK,
    _C_MUTED,
    _C_PRIMARY,
    _H,
    _W,
    _add_para,
    _clip_text,
    _footer,
    _rect,
    _textbox,
    pptx_available,
)
