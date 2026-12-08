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


#: 可用版式（B5-28）。值即 `Section.layout` 的取值。
#:
#: 每种版式解决一类内容的排版问题，不是「换个花样」：
#:
#: | layout | 用在什么内容上 | 为什么不能共用一个版式 |
#: |---|---|---|
#: | `bullets` | 默认，3–8 条平行要点 | 通用 |
#: | `split` | 一条要点 + 一张图 | 图和文并排才读得通，上下堆会把图压扁 |
#: | `full-figure` | 一张要细看的图（结果图、流程图） | 缩到半页就看不见刻度 |
#: | `two-col` | 6 条以上、彼此并列 | 单列 8 条以上字号会降到读不了 |
#: | `table` | 「参数: 值」型内容（工艺参数、指标对比） | 排成段落读不出对应关系 |
#: | `conclusion` | 收尾的 2–4 条 | 要更大的字号和留白，与正文区分 |
LAYOUTS: tuple[str, ...] = (
    "bullets",
    "split",
    "full-figure",
    "two-col",
    "table",
    "conclusion",
)

#: 版式标记语法：`# 标题 [two-col]`。井号后跟标题，方括号里是版式名。
_LAYOUT_MARK = re.compile(r"\s*\[(?P<layout>[a-z\-]+)\]\s*$")


@dataclass(slots=True)
class Section:
    """PPT 里的一节。"""

    title: str
    bullets: list[str] = field(default_factory=list)
    #: 版式（见 `LAYOUTS`）。默认 `bullets`。
    layout: str = "bullets"
    #: 这一节要嵌的图（存储键）。空表示无图。
    #:
    #: 由 `build_outline_pptx(figures=...)` 按顺序分配：第 1 个 key 给
    #: 第一个「图1」条目所在的节，其余依次。
    figures: list[str] = field(default_factory=list)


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
    pending_layout = "bullets"

    def _flush(force_placeholder: bool) -> None:
        nonlocal pending_heading, pending_bullets, pending_layout
        if pending_heading is None and not pending_bullets:
            return
        title = pending_heading or "补充说明"
        sections.append(
            Section(
                title=title,
                bullets=pending_bullets or (["（本节待补充）"] if force_placeholder else []),
                layout=pending_layout,
            )
        )
        pending_heading = None
        pending_bullets = []
        pending_layout = "bullets"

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
            # 从标题里摘出版式标记（`# 主要结果 [two-col]`）。
            # 摘掉的只有方括号那一截：标题本身原样留着，
            # 否则用户会看到「主要结果 」后面多一个空格。
            mark = _LAYOUT_MARK.search(heading)
            pending_layout = mark.group("layout") if mark else "bullets"
            if mark:
                heading = heading[: mark.start()].strip()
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
    theme_id: str | None = None,
    template_id: str | None = None,
    figures: list[str] | None = None,
) -> tuple[bytes, str, list[str]]:
    """按大纲生成 .pptx，返回 (字节流, 文件名)。"""
    available, reason = pptx_available()
    if not available:
        raise ApiError(
            503,
            "PPTX_NOT_INSTALLED",
            reason,
            {"how_to_fix": 'pip install "python-pptx>=1.0,<2.0"'},
        )

    # 主题在第一个 slide 之前设（见 achievement.build_pptx 的同类说明）
    _set_theme(resolve_theme(theme_id))

    # ## 模板的两种用法（B5-26）
    #
    #   ① **大纲为空 + 选了模板** → 按模板生成骨架（每节带占位条目）
    #   ② **大纲非空 + 选了模板** → 按用户大纲走，模板只用来算「缺哪几节」
    #
    # 优先级不能反：用户写了 5 节、系统按模板覆盖成 6 节，等于把他写的丢了。
    template = resolve_template(template_id)
    if not (outline or "").strip():
        if template is None:
            raise ApiError(
                400,
                "OUTLINE_EMPTY",
                "大纲是空的。要么写点内容，要么选一套模板自动生成骨架",
            )
        outline = _skeleton_text(template)

    sections = parse_outline(outline)

    # 提示列表（图分配 / 模板缺节都往里加）
    missing_hints: list[str] = []

    # 图按「图N」条目分配（B5-27）
    attached = _attach_figures(sections, list(figures or []))
    if figures and attached < len(figures):
        missing_hints.append(
            f"有 {len(figures) - attached} 张图没找到对应的「图N」条目，"
            "已跳过（不会塞进不相关的章节）"
        )

    # 有模板时算一遍「缺哪些节」，作为提示返回给用户。
    # 不自动插入缺失的节 —— 那会打乱用户已排好的顺序。
    if template is not None:
        missing = merge_missing(template, [s.title for s in sections])
        if missing:
            titles = "、".join(title for title, _ in missing)
            missing_hints.append(
                f"对照「{template.label}」模板，还缺这些节：{titles}"
            )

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
    # 有真图嵌入时不再生成「图表清单页」：同一张图先在大图页出现、
    # 又在清单里列一次，听众会以为有两张图。
    embedded_count = sum(len(s.figures) for s in sections)
    figures = [] if embedded_count > 0 else _collect_figures(sections)
    conclusion_section, conclusion_bullets = _find_conclusion(sections)
    # 被结论页接管的节不再单独出正文页 —— 否则同一批条目出现两次。
    body_sections = [s for s in sections if s is not conclusion_section]

    front_count = len(prs.slides._sldIdLst)  # 封面（+ 目录）
    body_pages = sum(_slide_count_for(s) for s in body_sections)
    extra_pages = (1 if figures else 0) + (1 if conclusion_bullets else 0)
    total = front_count + body_pages + extra_pages
    page = front_count

    # 记录「哪一页对应哪一节」，供讲稿备注使用（B5-31）。
    # 顺序必须与 add_slide 一致，否则备注会错位一整页 ——
    # 错位的备注比没有备注更糟（演讲者照着上一页讲当前页）。
    note_pages: list[tuple[Section, list[str], int]] = []

    for section_index, section in enumerate(body_sections, start=1):
        chunks = _split_bullets(section.bullets)
        for index, chunk in enumerate(chunks):
            page += 1
            suffix = f"（{index + 1}/{len(chunks)}）" if len(chunks) > 1 else ""
            # 图只挂在第一张续页上：其余页是条目续排，再放一次图就重复了
            page_figures = section.figures if index == 0 else []
            _section_slide(
                prs,
                section.title + suffix,
                chunk,
                index,
                page,
                total,
                layout=section.layout if index == 0 else "bullets",
                figures=page_figures,
            )
            note_pages.append((section, chunk, section_index))

    # 图表清单页：正文后、结论前。没有图注就跳过，不留空白页。
    if figures:
        page += 1
        _figure_list_slide(prs, figures, page, total)

    # 结论页：末页固定版式。取不到合适数量的结论条目就跳过。
    if conclusion_bullets:
        page += 1
        _conclusion_slide(prs, conclusion_bullets, page, total)

    # ---- 讲稿备注（B5-31）----
    #
    # 必须在 `prs.save` **之前**写：备注也在这个文件里，save 之后再改
    # 只会改内存对象，导出的字节流里没有。
    #
    # 校验（不引入新数字）在 `attach_notes` 内部做，越界的页整页跳过。
    notes = build_notes_for_deck(
        title=title,
        author=author,
        cover_sections=sections,
        body_pages=note_pages,
        total_sections=len(body_sections),
    )
    note_warnings = attach_notes(
        prs, notes, allowed_numbers=allowed_numbers_from(sections)
    )
    missing_hints.extend(note_warnings)

    buffer = io.BytesIO()
    prs.save(buffer)
    buffer.seek(0)

    safe = "".join(ch for ch in (title or "汇报") if ch not in '\\/:*?"<>|').strip()
    filename = f"{safe}_{datetime.now().strftime('%Y%m%d')}.pptx"
    logger.info(
        "按大纲制作 PPT：%d 节 / %d 页（模板 %s）",
        len(sections),
        len(prs.slides._sldIdLst),
        template.id if template is not None else "无",
    )
    # 第四个返回值是提示（B5-26）。调用方拼进响应里给用户看；
    # 不用日志，因为用户看不到日志。
    return buffer.getvalue(), filename, missing_hints


def _skeleton_text(template: Template) -> str:
    """把模板展开成大纲文本（供 `parse_outline` 消费）。

    ## 为什么拼成文本再解析，而不是直接构造 Section

    走同一条解析路径才能保证「骨架」与「用户手写」在后续所有环节
    （条目上限、补占位、结论页识别）行为完全一致。
    直接构造 Section 等于给骨架开一条旁路，两条路径的差异会随时间变大。
    """
    # ## 标题必须带 markdown 井号
    #
    # `parse_outline` 的规则是「不带序号的短句，只在一节的开头才当标题」——
    # 第二节之后的裸标题会被当成**上一节的条目**（实测：整份骨架被解析成
    # 1 节 12 条，「研究方法」"主要结果"全成了条目）。
    #
    # 用 `# ` 而不用「1. 」：井号在 `_HEADING_PATTERNS` 里是第三组，
    # 捕获组只取井号后的文字，**不会把序号带进节标题**；
    # 而「1. 研究背景」会让正文页标题变成「1. 研究背景」，
    # 与目录页自己加的序号叠成两个编号。
    lines: list[str] = []
    for section_title, placeholders in skeleton_sections(template):
        lines.append(f"# {section_title}")
        for item in placeholders:
            lines.append(f"- {item}")
        lines.append("")
    return "\n".join(lines).strip()


#: `_fit_font` 的字号阶梯（B5-28）。
#:
#: 从大到小试，第一个放得下的就用。为什么是 16/14/12 这三个：
#: 16pt 在 3 米外能读（投影常见距离），14pt 是正文下限，
#: 12pt 再小就只能近看 PPT 屏幕了 —— 再往下不如截断，让用户自己改。
_FIT_SIZES: tuple[int, ...] = (16, 14, 12)

#: 单行文字的行距倍数。与 `_add_para` 的默认 `line` 保持一致，
#: 否则 `_fit_font` 算出的容量与实际渲染对不上（会溢出）。
_FIT_LINE = 1.5


def _fit_font(
    text: str,
    *,
    width: float,
    height: float,
    sizes: tuple[int, ...] = _FIT_SIZES,
    line: float = _FIT_LINE,
) -> tuple[int, str]:
    """先降字号，仍放不下才截断；返回 (字号, 最终文本)。

    ## 为什么不是直接截断（B5-28 的核心）

    原来的 `_clip_text(text, 90)` 是**硬截 90 字**。它的后果不是「排版不好看」，
    而是**内容丢失**：用户写了一条 120 字的要点，导出后少了 30 字，
    而界面上没有任何提示 —— 他会以为 PPT 里是完整的。

    降字号能救回大部分情况：90 字在 16pt 时放不下，14pt 常常就够了。
    只有 12pt 都放不下才截断，且截断发生在**降了两档之后**，
    被牺牲的信息量小得多。

    ## 容量怎么估

    中文按「1 字宽 ≈ 1 个字号」估：给定宽度（英寸）÷ 字号（pt）× 72
    得到每行字数；给定高度 ÷ (字号 × 行距) 得到行数。

    这是估算，不是精确排版（精确要渲染后测量，python-pptx 做不到）。
    偏保守更好：估少了会提前降字号，最多的代价是字小一档；
    估多了会溢出，那是「文字跑到页面外」，用户一眼看到坏了。
    """
    raw = (text or "").strip()
    if raw == "":
        return sizes[-1], ""

    for size in sizes:
        if len(raw) <= _capacity(size, width, height, line):
            return size, raw

    # 全部放不下：用最小字号，按它的容量截断
    smallest = sizes[-1]
    return smallest, _clip_text(raw, _capacity(smallest, width, height, line))


def _capacity(size: int, width: float, height: float, line: float) -> int:
    """给定字号下这一块能放多少字（估算，见 `_fit_font`）。"""
    chars_per_line = max(1, int((width * 72) / size))
    lines = max(1, int((height * 72) / (size * line)))
    return chars_per_line * lines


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

    slide = _blank_slide(prs)
    _rect(slide, 0, 0, 0.28, _H, _t().primary)

    _, tf = _textbox(slide, 1.15, 2.05, 10.6, 1.5)
    _add_para(tf, title or "科研进展汇报", size=_FONT_SIZE["cover_title"], bold=True, color=_t().ink, first=True, line=1.2)

    if subtitle:
        _, tfs = _textbox(slide, 1.15, 3.35, 10.6, 0.6)
        _add_para(tfs, subtitle, size=_FONT_SIZE["cover_subtitle"], color=_t().muted, first=True)

    _rect(slide, 1.15, 4.5, 1.1, 0.045, _t().primary)

    parts = []
    if author:
        parts.append(author)
    parts.append(f"共 {section_count} 节")
    parts.append(datetime.now().strftime("%Y-%m-%d"))
    _, tfm = _textbox(slide, 1.15, 4.85, 10.6, 0.4)
    _add_para(tfm, "　·　".join(parts), size=_FONT_SIZE["cover_meta"], color=_t().faint, first=True)


def _toc_slide(prs, sections: list[Section]) -> None:
    """目录页：两列铺开，每项带序号。"""
    slide = _blank_slide(prs)
    _rect(slide, 0, 0, 0.28, _H, _t().primary)

    _, tf = _textbox(slide, 0.78, 0.55, 11, 0.9)
    _add_para(tf, "目录", size=_FONT_SIZE["page_title"], bold=True, color=_t().ink, first=True)
    _rect(slide, 0.78, 1.5, 0.9, 0.045, _t().primary)

    # 两列：左列前一半，右列后一半。单列铺 10 节会挤出页面。
    half = (len(sections) + 1) // 2
    for column, group in enumerate((sections[:half], sections[half:])):
        x = 0.78 + column * 6.05
        y = 1.95
        for offset, section in enumerate(group):
            seq = offset + 1 + (0 if column == 0 else half)
            _, tfn = _textbox(slide, x, y, 0.5, 0.4)
            _add_para(tfn, f"{seq:02d}", size=_FONT_SIZE["toc_seq"], bold=True, color=_t().primary, first=True)
            _, tft = _textbox(slide, x + 0.48, y, 5.0, 0.4)
            _add_para(tft, _clip_text(section.title, 26), size=_FONT_SIZE["toc_item"], color=_t().ink, first=True)
            y += 0.62


def _section_slide(
    prs,
    heading: str,
    bullets: list[str],
    chunk_index: int,
    page: int,
    total: int,
    *,
    layout: str = "bullets",
    figures: list[str] | None = None,
) -> None:
    """一节一页。按 `layout` 分派到具体排版（B5-28）。

    ## 为什么标题栏不在各版式里重复

    六种版式的标题区完全一样（色带 + 标题 + 短横线 + 页脚）。
    放在这里统一画，各版式函数只管「正文区从 y=1.95 往下」——
    否则改一次标题样式要改六处，且必然有一处忘记。
    """
    slide = _blank_slide(prs)
    _rect(slide, 0, 0, 0.28, _H, _t().primary)

    _, tf = _textbox(slide, 0.78, 0.55, 11.4, 0.9)
    _add_para(
        tf,
        _clip_text(heading, 40),
        size=_FONT_SIZE["section_title"],
        bold=True,
        color=_t().ink,
        first=True,
        line=1.25,
    )
    _rect(slide, 0.78, 1.5, 0.9, 0.045, _t().primary)

    body = figures or []
    if layout == "two-col":
        _layout_two_col(slide, bullets)
    elif layout == "table":
        _layout_table(slide, bullets)
    elif layout == "split":
        _layout_split(slide, bullets, body)
    elif layout == "full-figure":
        _layout_full_figure(slide, bullets, body)
    elif layout == "conclusion":
        _layout_conclusion(slide, bullets)
    else:
        # 未知 layout 退回 bullets：与 `ppt_theme.resolve` 同一口径，
        # 外观配置传错不该让整份 PPT 失败
        _layout_bullets(slide, bullets)

    _footer(slide, page, total)


def _layout_bullets(slide, bullets: list[str], *, top: float = 1.95) -> None:
    """默认版式：单列条目 + 项目符号。

    条目写满时用 `_fit_font` 降字号而不是硬截 —— 见 `_fit_font` 的说明。
    """
    y = top
    step = 0.62 if len(bullets) <= 5 else 0.5
    width = 11.1

    for bullet in bullets:
        size, text = _fit_font(bullet, width=width, height=step)
        _rect(slide, 0.82, y + 0.14, 0.075, 0.075, _t().primary, radius=True)
        _, tfb = _textbox(slide, 1.08, y, width, step)
        _add_para(
            tfb,
            text,
            size=size,
            color=_t().ink if len(bullets) <= 5 else _t().muted,
            first=True,
            line=_FIT_LINE,
        )
        y += step


def _layout_two_col(slide, bullets: list[str]) -> None:
    """两列版式：6 条以上并列内容用。

    ## 为什么按「左半 + 右半」切而不是「奇偶交替」

    奇偶交替（1,3,5 在左）读起来要左右跳。按前后半段切（前 3 条在左）
    符合从上到下、从左到右的阅读顺序。
    """
    if len(bullets) <= 1:
        _layout_bullets(slide, bullets)
        return

    half = (len(bullets) + 1) // 2
    groups = (bullets[:half], bullets[half:])
    col_w = 5.5
    step = min(0.62, 4.9 / max(1, half))

    for column, group in enumerate(groups):
        x = 0.78 + column * (col_w + 0.35)
        y = 1.95
        for bullet in group:
            size, text = _fit_font(bullet, width=col_w - 0.3, height=step)
            _rect(slide, x + 0.04, y + 0.14, 0.075, 0.075, _t().primary, radius=True)
            _, tfb = _textbox(slide, x + 0.3, y, col_w - 0.3, step)
            _add_para(tfb, text, size=size, color=_t().ink, first=True, line=_FIT_LINE)
            y += step


def _split_kv(bullet: str) -> tuple[str, str] | None:
    """把「标签：值」型条目拆成两段；拆不开返回 None。

    ## 认哪些分隔符

    中文全角冒号「：」是主流；也认半角「:」和「=」（`致密度=99.2%`）。
    **不认「-」**：条目里带连字符的太多（「Ti-6Al-4V」），
    按它切会把材料名切成两半。
    """
    for sep in ("：", ":", "="):
        if sep in bullet:
            left, _sep, right = bullet.partition(sep)
            left = left.strip()
            right = right.strip()
            if left and right:
                return left, right
    return None


def _layout_table(slide, bullets: list[str]) -> None:
    """表格版式：把「标签：值」条目排成两列。

    ## 为什么用真表格而不是两个文本框

    真表格的行高自动对齐，值那一列起点一致 —— 排成「左标签右值」的
    两列文本时，标签长度不一会让值的起点参差不齐，看着像没对齐。

    ## 拆不出「标签：值」时退回 bullets

    强行把一句话塞进「值」格里，右列会变成一长段文字，表格反而更难读。
    """
    from pptx.util import Inches

    pairs = [pair for pair in (_split_kv(b) for b in bullets) if pair is not None]
    if len(pairs) < 2 or len(pairs) < len(bullets) // 2:
        _layout_bullets(slide, bullets)
        return

    rows = len(pairs) + 1
    table_shape = slide.shapes.add_table(
        rows, 2, Inches(0.78), Inches(1.95), Inches(11.4), Inches(0.42 * rows)
    )
    table = table_shape.table
    # 标签列窄、值列宽：值通常是数据，需要更多宽度
    table.columns[0].width = Inches(3.4)
    table.columns[1].width = Inches(8.0)

    headers = ("项目", "内容")
    for column, text in enumerate(headers):
        cell = table.cell(0, column)
        cell.text = ""
        para = cell.text_frame.paragraphs[0]
        run = para.add_run()
        run.text = text
        from app.services.achievement import _apply_font

        _apply_font(run, 13, True, _t().primary)

    for index, (label, value) in enumerate(pairs, start=1):
        for column, text in enumerate((label, value)):
            cell = table.cell(index, column)
            cell.text = ""
            para = cell.text_frame.paragraphs[0]
            run = para.add_run()
            run.text = _clip_text(text, 60)
            from app.services.achievement import _apply_font

            _apply_font(run, 13, column == 0, _t().ink if column else _t().muted)


def _layout_conclusion(slide, bullets: list[str]) -> None:
    """结论版式：更大的字号 + 更多留白，与正文页区分。

    ## 为什么单独一个版式而不是「bullets 调大字号」

    结论页的任务是「让听众记住最后几句话」。它需要的是**稀疏**：
    3 条结论占满一页时，字号可以到 20pt；同样的 3 条放在正文里用 16pt，
    听众会把它当成「又一页内容」而不是「该记住的东西」。
    """
    y = 2.3
    step = 1.05 if len(bullets) <= 3 else 0.8
    for bullet in bullets:
        size, text = _fit_font(bullet, width=10.8, height=step, sizes=(20, 18, 16))
        _rect(slide, 0.82, y + 0.2, 0.09, 0.09, _t().primary, radius=True)
        _, tfb = _textbox(slide, 1.15, y, 10.6, step)
        _add_para(tfb, text, size=size, color=_t().ink, first=True, line=1.5)
        y += step


def _layout_split(slide, bullets: list[str], figures: list[str]) -> None:
    """左文右图：一条要点配一张图（B5-27）。

    没有可用图时退回 bullets —— 留一个空框比没图更难看。
    """
    from app.services.achievement import _figure_path, _fit_image

    image = _figure_path(figures[0]) if figures else None
    if image is None:
        _layout_bullets(slide, bullets)
        return

    _layout_bullets(slide, bullets, top=1.95)
    # 图放右侧，占 4.6 英寸宽；高度按 16:9 内容区留足
    _fit_image(slide, image, 7.6, 2.1, 4.4, 4.3)


def _layout_full_figure(slide, bullets: list[str], figures: list[str]) -> None:
    """整页大图 + 图注（B5-27）。

    ## 为什么图注取第一条 bullet

    大纲里「图1 xxx」这一条既是图注、也是这一节的全部内容。
    把 bullets 全塞在图片下方会挤掉图的高度 —— 而 full-figure 的意义
    就是「这张图要看清」，图注只需要一行。
    其余条目若存在，缩到图注下方一行小字（不丢信息，但不抢占版面）。
    """
    from app.services.achievement import _figure_path, _fit_image

    image = _figure_path(figures[0]) if figures else None
    if image is None:
        _layout_bullets(slide, bullets)
        return

    caption = bullets[0] if bullets else ""
    # 图区尽量大：1.9–6.35（4.45 高）× 11.4 宽，图注压在最下。
    #
    # **实际画出来的宽度受原图纵横比限制**：`_fit_image` 是等比缩放，
    # 一张 800×500（1.6:1）的图在 4.45 高的框里只能到 7.1 英寸宽
    # （约页宽的 53%）—— 两侧留白不是没铺满，是不能再放大否则变形。
    # 想要更满只能裁图，而裁图会切掉坐标轴刻度，得不偿失。
    _fit_image(slide, image, 0.95, 1.9, 11.4, 4.45)

    if caption:
        size, text = _fit_font(caption, width=11.2, height=0.5)
        _, tfc = _textbox(slide, 0.9, 6.4, 11.2, 0.42)
        _add_para(tfc, text, size=min(size, 12), color=_t().muted, first=True, line=1.4)

    # 第 2 条起的小字（若有）
    extra = bullets[1:]
    if extra:
        _, tfe = _textbox(slide, 0.9, 6.78, 11.2, 0.3)
        _add_para(
            tfe,
            _clip_text("　".join(extra), 110),
            size=9.5,
            color=_t().faint,
            first=True,
        )


def _attach_figures(sections: list[Section], figure_keys: list[str]) -> int:
    """把图片按顺序挂到「图N」条目所在的节上，返回实际挂上的张数。

    ## 分配规则

    遍历所有节的条目，凡是匹配 `_FIGURE_PATTERN`（「图1」「图 2」「图一」）
    的，按**出现顺序**依次消耗 `figure_keys`。第 1 个「图1」拿第 1 张图，
    第 2 个「图2」拿第 2 张 —— 与用户在成果页选的顺序一致。

    ## 为什么不在匹配不上时硬塞

    用户选了 3 张图，但大纲里只写了 2 个「图X」条目。多出来的第 3 张
    **不硬塞进某一节**：那会让「图3」出现在与它无关的章节里，
    而听众会以为那是该节的证据。少挂一张是「没展示」，挂错位置是「误导」。

    ## layout 怎么定

    - 该节原本写了 `split` → 保持（用户明确要图文并排）；
    - 原本是 `bullets` → 改成 `full-figure`（有图时默认给足版面）；
    - 其余版式（two-col / table / conclusion）→ **改回 bullets 再挂图**，
      因为它们没有放图的位置；不挂图会浪费用户选的图。

    返回「挂上几张」而不是「传进来几张」：调用方可据此提示
    「有 1 张图没找到对应条目」。
    """
    if not figure_keys:
        return 0

    remaining = list(figure_keys)
    attached = 0
    for section in sections:
        for bullet in section.bullets:
            if not remaining:
                return attached
            if not _FIGURE_PATTERN.match(bullet.strip()):
                continue
            section.figures = [remaining.pop(0)]
            if section.layout == "bullets":
                section.layout = "full-figure"
            elif section.layout not in ("split", "full-figure"):
                section.layout = "bullets"
            attached += 1
    return attached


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
    slide = _blank_slide(prs)
    _rect(slide, 0, 0, 0.28, _H, _t().primary)

    _, tf = _textbox(slide, 0.78, 0.55, 11.4, 0.9)
    _add_para(
        tf,
        "图表清单",
        size=_FONT_SIZE["page_title"],
        bold=True,
        color=_t().ink,
        first=True,
        line=1.25,
    )
    _rect(slide, 0.78, 1.5, 0.9, 0.045, _t().primary)

    y = 1.95
    step = 0.62 if len(figures) <= 5 else 0.5
    size = _FONT_SIZE["bullet_large"] if len(figures) <= 5 else _FONT_SIZE["bullet_small"]

    for figure in figures:
        _rect(slide, 0.82, y + 0.14, 0.075, 0.075, _t().primary, radius=True)
        _, tff = _textbox(slide, 1.08, y, 11.1, step)
        _add_para(
            tff,
            _clip_text(figure, _MAX_BULLET_CHARS),
            size=size,
            color=_t().ink,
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
    slide = _blank_slide(prs)
    _rect(slide, 0, 0, 0.28, _H, _t().primary)

    _, tf = _textbox(slide, 0.78, 0.55, 11.4, 0.9)
    _add_para(
        tf,
        "结论",
        size=_FONT_SIZE["page_title"],
        bold=True,
        color=_t().ink,
        first=True,
        line=1.25,
    )
    _rect(slide, 0.78, 1.5, 0.9, 0.045, _t().primary)

    y = 2.1
    for bullet in bullets:
        _rect(slide, 0.82, y + 0.16, 0.09, 0.09, _t().primary, radius=True)
        _, tfb = _textbox(slide, 1.12, y, 11.0, 0.7)
        _add_para(
            tfb,
            _clip_text(bullet, _MAX_BULLET_CHARS),
            size=_FONT_SIZE["conclusion_item"],
            color=_t().ink,
            first=True,
            line=1.5,
        )
        y += 0.85

    _footer(slide, page, total)


# 排版常量与函数从 achievement.py 借；放在文件末尾导入，
# 避免与 achievement 的模块级常量定义顺序打架。
from app.services.achievement import (  # noqa: E402
    _blank_slide,
    _H,
    _W,
    _add_para,
    _clip_text,
    _footer,
    _rect,
    _set_theme,
    _t,
    _textbox,
    pptx_available,
)
from app.services.ppt_theme import resolve as resolve_theme  # noqa: E402
from app.services.ppt_notes import (  # noqa: E402
    allowed_numbers_from,
    attach_notes,
    build_notes_for_deck,
)
from app.services.ppt_templates import (  # noqa: E402
    Template,
    merge_missing,
    resolve as resolve_template,
    skeleton_sections,
)
