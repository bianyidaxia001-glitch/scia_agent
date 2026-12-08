"""PPT 讲稿备注（B5-31，2026-12-08）。

## 这个模块的两个职责

1. **生成本地讲稿**：把每页的条目改写成可以照着念的口语提词，写进
   `notes_slide`（演讲者视图里看得到，投影上看不到）。
2. **拦住新数字**：任何进入备注区的文本，其数字必须在「允许集」里。

## 为什么默认本地拼装、不调模型

讲稿是**照着念**的东西，不是创作。条目本身已经是用户写的要点，
拼装只是加「这一页讲什么」「第一条…第二条…」这类连接词。

调模型的风险是：它会「润色」出「本次实验将孔隙率降低了 12.7%」这种
听起来很专业的句子 —— 而原文里根本没有 12.7%。演讲者照着念，
在答辩现场把编的数字说出口，比 PPT 排版难看严重得多。

所以默认路径**不产生任何原文没有的内容**，也就没有编造的可能。

## 允许集是什么

「PPT 正文里已经出现的数字」的集合。规则：

    讲稿里的每个数字 → 必须能在正文里找到同样的数字

数字归一化后再比对（`12.70` 与 `12.7` 视为同一个，`1,180` 与 `1180` 同）。
不归一化会让「12.70」被判成新数字，而它只是写法不同 —— 误报会让
用户学会忽略这条警告，那校验就废了。

## 为什么校验放在写进文件之前

备注一旦写进 .pptx 就没法在导出流程里撤回（文件已经给用户了）。
校验必须在 `attach_notes` 之前跑，发现越界就**不写备注**并如实告知，
而不是「写了但提示一下」—— 后者用户不会去看提示，直接上台念。
"""

from __future__ import annotations

import logging
import re
import unicodedata

from app.services.ppt_outline import Section

logger = logging.getLogger(__name__)

#: 从文本里抓数字。覆盖：整数、小数、负数、百分比、千分位。
#:
#: 刻意**不抓**「第3节」这类序号：那是结构标记，不是数据。
#: 但抓出来也无害 —— 序号一定在正文里（节标题里就有），能通过校验。
_NUMBER_RE = re.compile(r"-?\d[\d,，]*(?:\.\d+)?")


def extract_numbers(text: str) -> set[str]:
    """抽取文本里的数字，归一化后返回集合。

    ## 归一化做了什么

    - 全角数字转半角（`１２` → `12`）：中文输入法下常见；
    - 去掉千分位逗号（`1,180` → `1180`）；
    - 去掉小数末尾的 0（`12.70` → `12.7`）：`12.70` 与 `12.7` 是同一个数。

    不归一化会让三种常见写法互相判成「新数字」，误报一多，
    这条校验就没人看了。
    """
    result: set[str] = set()
    # 先对**整段**做 NFKC：全角数字、全角句号、全角逗号都会变成半角，
    # 之后正则里的 `\.` 才能匹配到「１２．７」那个小数点。
    # 只在 `_normalize_number` 里转是不够的 —— 那时数字已经被正则切断了
    # （实测「１２．７」被切成 "12" 和 "7" 两个数）。
    normalized_text = unicodedata.normalize("NFKC", text or "")
    for raw in _NUMBER_RE.findall(normalized_text):
        value = _normalize_number(raw)
        if value:
            result.add(value)
    return result


def _normalize_number(raw: str) -> str:
    # NFKC：全角数字/逗号统一成半角
    text = unicodedata.normalize("NFKC", raw).replace(",", "").strip()
    if text in ("", "-", "."):
        return ""
    # 末尾的 0 去掉，但保留「12.0」的整数部分写法（12.0 → 12）
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def find_new_numbers(draft: str, allowed: set[str]) -> list[str]:
    """返回 draft 里出现但允许集里没有的数字（保持出现顺序，去重）。

    返回列表而不是集合：错误提示要按「先出现先报」，用户更容易定位。
    """
    seen: set[str] = set()
    offenders: list[str] = []
    normalized_draft = unicodedata.normalize("NFKC", draft or "")
    for raw in _NUMBER_RE.findall(normalized_draft):
        value = _normalize_number(raw)
        if not value or value in allowed or value in seen:
            continue
        seen.add(value)
        offenders.append(raw.strip())
    return offenders


# ---------------------------------------------------------------------------
# 讲稿拼装
# ---------------------------------------------------------------------------

#: 条目之间用的连接词。三个一组循环，避免整篇都是「其次」。
_CONNECTORS = ("首先", "其次", "然后", "另外", "最后")


def build_section_note(title: str, bullets: list[str], *, index: int, total: int) -> str:
    """为一页正文生成讲稿。

    ## 为什么开头要报「第几节」

    演讲者低头看备注时，第一件要确认的是「现在讲到哪了」。
    报页码不如报节位置 —— 页码会因为续页而对不上节。

    ## 为什么条目要加连接词

    裸条目念出来是「激光功率 200W。扫描速度 800。层厚 30 微米。」
    —— 三个句号，像在念清单。加「首先/其次」之后是一段话。
    这只是**连接词**，不改变内容，所以不会引入新信息。
    """
    parts: list[str] = []
    if total > 1:
        parts.append(f"（第 {index} 节，共 {total} 节）")
    if title:
        parts.append(f"这一页讲{title}。")

    if not bullets:
        parts.append("这一页没有要点，简要带过即可。")
        return "".join(parts)

    if len(bullets) == 1:
        parts.append(f"要点是：{_strip_bullet(bullets[0])}。")
    else:
        for position, bullet in enumerate(bullets):
            connector = _CONNECTORS[min(position, len(_CONNECTORS) - 1)]
            text = _strip_bullet(bullet)
            if position == 0:
                parts.append(f"{connector}，{text}；")
            elif position == len(bullets) - 1:
                parts.append(f"{connector}，{text}。")
            else:
                parts.append(f"{connector}，{text}；")
    return "".join(parts)


def _strip_bullet(text: str) -> str:
    """去掉条目末尾的句号，避免拼出「。。」。

    只动尾部标点，不改字。改字就有编造风险（哪怕只是同义替换）。
    """
    cleaned = (text or "").strip()
    while cleaned and cleaned[-1] in "。.；;，,、":
        cleaned = cleaned[:-1].rstrip()
    return cleaned


def build_cover_note(title: str, section_titles: list[str], author: str | None) -> str:
    """封面讲稿：自我介绍 + 一句话预告结构。"""
    parts = []
    if author:
        parts.append(f"各位老师好，我是{author}。")
    else:
        parts.append("各位老师好。")
    parts.append(f"今天汇报的题目是《{title}》。")
    if section_titles:
        count = len(section_titles)
        listed = "、".join(section_titles[:4])
        if count > 4:
            listed += "等内容"
        parts.append(f"全文共 {count} 部分，依次是{listed}。")
    return "".join(parts)


def build_notes_for_deck(
    *,
    title: str,
    author: str | None,
    cover_sections: list[Section],
    body_pages: list[tuple[Section, list[str], int]],
    total_sections: int,
) -> dict[int, str]:
    """为整份 PPT 生成备注，返回 `{页序号(从 0 起): 讲稿}`。

    ## 页序号从 0 起

    `prs.slides` 是 0 基的。写成 1 基会让所有备注错位一页 ——
    而错位的备注比没有备注更糟：演讲者会照着上一页的提词讲当前页。

    ## 只给正文页与封面生成

    目录页、图表清单页、结论页**不生成**：
    - 目录页：一眼看得完，不需要提词；
    - 图表清单页：只是索引；
    - 结论页：由 `_find_conclusion` 单独处理，条目本身就是要念的话。

    空白备注比错误的备注好。
    """
    notes: dict[int, str] = {}

    # 封面是第 0 页
    notes[0] = build_cover_note(
        title, [s.title for s in cover_sections], author
    )

    # 正文页：`body_pages` 里给的是 (节, 该页条目, 该节序号)
    for offset, (section, bullets, section_index) in enumerate(body_pages):
        page = 1 + offset
        notes[page] = build_section_note(
            section.title, bullets, index=section_index, total=total_sections
        )

    return notes


def attach_notes(prs, notes: dict[int, str], *, allowed_numbers: set[str]) -> list[str]:
    """把备注写进 `notes_slide`；返回被拦下的说明（空表示全部写入）。

    ## 越界时整页不写

    发现某页讲稿含新数字 → 那一页**不写**，并返回一条说明。

    只跳过那一页而不是整份作废：其余页的讲稿是对的，因为一页有问题
    就让全部备注消失，演讲者会以为功能坏了。

    ## 逐页校验而不是整体校验

    整体校验只能告诉用户「有越界」，说不清是哪一页；
    逐页能直接说「第 5 页的讲稿里出现了正文没有的数字 12.7，已跳过该页备注」。
    """
    warnings: list[str] = []
    slides = list(prs.slides)

    for page, text in sorted(notes.items()):
        if page >= len(slides):
            continue
        offenders = find_new_numbers(text, allowed_numbers)
        if offenders:
            warnings.append(
                f"第 {page + 1} 页讲稿里出现了正文没有的数字"
                f"（{'、'.join(offenders[:3])}），已跳过该页备注"
            )
            continue
        try:
            slides[page].notes_slide.notes_text_frame.text = text
        except Exception as exc:  # noqa: BLE001 - 备注写失败不该让整份导出失败
            logger.warning("写备注失败（第 %s 页）：%s", page + 1, exc)
            warnings.append(f"第 {page + 1} 页备注写入失败，其余页不受影响")

    return warnings


def allowed_numbers_from(sections: list[Section]) -> set[str]:
    """允许集 = 所有节标题 + 所有条目里出现过的数字。

    不含页脚页码：页码是系统生成的，讲稿里提到「第 3 节」时
    那个 3 来自节序号，也在标题/条目之外 —— 所以额外把
    1..len(sections) 也放进去，避免「第 3 节」被判成新数字。
    """
    allowed: set[str] = set()
    for section in sections:
        allowed |= extract_numbers(section.title)
        for bullet in section.bullets:
            allowed |= extract_numbers(bullet)
    # 节序号
    for number in range(1, len(sections) + 1):
        allowed.add(str(number))
    return allowed
