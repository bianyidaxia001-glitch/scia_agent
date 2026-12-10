"""参考文献格式化（C-1）。

系统能**导入** BibTeX 却不能**导出**任何标准引用格式，这是明显的不对称：文献进了库，
用到论文里时还得手工抄一遍。本模块补齐导出侧。

## 只做纯函数

格式化不碰数据库、不碰 session，入参是 Document 列表，出参是字符串。
理由：格式规则最容易被人工核对（拿 3 条文献四种格式一眼就能看出来对不对），
纯函数才能用一个测试文件把所有边界钉死。

## 作者姓名的启发式

库里的 `authors` 是字符串数组，没有结构化拆分。这里按"是否含空格"判断中西文：

- 含空格 → 视为西文 `Given Family`，取最后一个词为姓；
- 不含空格 → 视为中文姓名，整体作为一个单位。

这是启发式而非强解析。带连字符的复姓（如 `Jean-Pierre Dupont`）按最后一段取姓，
结果正确；`van der Waals` 这类多段姓氏会被误判为 `Waals`——因此**不追求学术级精确**，
而是在文档里写明"导出结果建议人工复核作者项"。宁可说清楚边界，也不假装能完美解析。

## 缺字段的降级

库里的文献常缺卷、期、页码（四源 API 多数不回传）。缺失时**直接省略该项**，
不输出占位符——`None`、`undefined`、`—` 出现在参考文献里会让整条失效。
"""

from __future__ import annotations

import html
from typing import Literal

Style = Literal["gbt7714", "apa", "ieee", "bibtex", "mla", "chicago"]

#: 样式的中文名。**放在后端而不是前端**：加一种样式只改这里一处，
#: 前端下拉从 `GET /papers/citation-styles` 拉，不需要跟着改（A2）。
STYLE_LABELS: dict[str, str] = {
    "gbt7714": "GB/T 7714（中文期刊通用）",
    "apa": "APA 7（心理学 / 教育学）",
    "ieee": "IEEE（工科会议 / 期刊）",
    "mla": "MLA 9（人文学科）",
    "chicago": "Chicago（历史 / 社科）",
    "bibtex": "BibTeX（LaTeX 用）",
}

# 各格式的作者截断规则：GB/T 7714 是"3 人以上用等"，APA 是"20 人以上用 …"，
# IEEE 是"6 人以上用 et al."。这里统一取保守值 3，并在超出时按各自语法收尾。
_MAX_AUTHORS = 3

_DOC_TYPE_TAG = {
    "manual": "J",
    "doi": "J",
    "link": "EB/OL",
    "bibtex": "J",
    "pdf": "J",
}


def format_references(documents: list, style: Style = "gbt7714") -> str:
    """把文献列表格式化为指定样式的参考文献文本。

    `documents` 只需具备 title / authors / year / venue / doi 属性（Document 或任何鸭子类型）。
    """
    if style == "gbt7714":
        lines = [_gbt7714(doc, index + 1) for index, doc in enumerate(documents)]
        return "\n".join(lines)
    if style == "apa":
        # APA 不编号，按作者姓氏字母序排列
        entries = sorted((_apa(doc) for doc in documents), key=lambda text: text.lower())
        return "\n\n".join(entries)
    if style == "ieee":
        return "\n".join(_ieee(doc, index + 1) for index, doc in enumerate(documents))
    if style == "mla":
        # MLA 9 的「Works Cited」按作者姓氏字母序排列，不编号。
        # 这里同样按首字母排序 —— 与 APA 一致的处理（见 `format_references` 的说明）。
        entries = sorted((_mla(doc) for doc in documents), key=lambda text: text.lower())
        return "\n\n".join(entries)
    if style == "chicago":
        # Chicago（作者-年份制 / Notes-Bibliography 的 Bibliography 形态）
        # 也是字母序、不编号。
        entries = sorted((_chicago(doc) for doc in documents), key=lambda text: text.lower())
        return "\n\n".join(entries)
    if style == "bibtex":
        # BibTeX 要求条目 key 全局唯一，重复 key 会让 .bib 文件无法被解析
        # （bibtex 报 "Repeated entry"，实际只保留一条）。同作者 + 同年 + 标题首词相同的
        # 文献很容易撞车，因此这里统一做一次去重，冲突时追加 a/b/c 后缀。
        used: dict[str, int] = {}
        entries: list[str] = []
        for doc in documents:
            key = _bibtex_key(doc, _clean_year(doc.year) or "0000")
            count = used.get(key, 0)
            used[key] = count + 1
            unique = key if count == 0 else f"{key}{chr(97 + count - 1)}"
            entries.append(_bibtex(doc, key=unique))
        return "\n\n".join(entries)
    raise ValueError(f"不支持的引用格式：{style}")


# ---------------- GB/T 7714-2015 ----------------


def _gbt7714(doc, index: int) -> str:
    """`[1] 作者. 题名[J]. 刊名, 年, 卷(期): 起-止页.` —— 缺项直接省略。

    ## 卷期页（B3-8，2026-12-04）

    GB/T 7714-2015 的期刊条目出版项格式是「刊名, 年, 卷(期): 起-止页」。
    此前 `volume/issue/pages` 三列都不存在，只能写「刊名, 年」，
    交上去的参考文献会被判「格式缺失」。

    拼装规则（照标准原文，不自由发挥）：
    - 卷与年之间用 `, ` 分隔；
    - 期紧跟卷、用括号包起来：`2024, 12(3)`；
    - 页码与出版项之间用 `: ` 分隔：`2024, 12(3): 45-52`；
    - **只有期没有卷**时写成 `2024(3)`（中文期刊常见：无卷号、只有期号）；
    - 页码原样输出（`S1` / `e1234` / `12-18` 都不动）。
    """
    authors = _format_authors_gbt(doc.authors)
    title = _clean(doc.title) or "（无题名）"
    tag = _DOC_TYPE_TAG.get(getattr(doc, "source_type", "manual"), "J")
    venue = _clean(doc.venue)
    year = _clean_year(doc.year)
    volume = _clean(getattr(doc, "volume", None))
    issue = _clean(getattr(doc, "issue", None))
    pages = _clean(getattr(doc, "pages", None))

    # 出版项 = 「刊名, 年, 卷(期)」。**有卷时年与卷之间是 ", "，
    # 无卷只有期时年是紧贴括号的「2023(7)」** —— 标准原文如此，
    # 写成「2023, (7)」会多一个逗号和一个空格，抽检一眼能看出来。
    location_parts: list[str] = []
    if venue:
        location_parts.append(venue)
    if volume:
        location_parts.append(year or "")
        location_parts.append(f"{volume}({issue})" if issue else volume)
    elif issue:
        # 无卷：年与期紧贴
        location_parts.append(f"{year}({issue})" if year else f"({issue})")
    elif year:
        location_parts.append(year)
    location_parts = [part for part in location_parts if part]

    location = ", ".join(location_parts)
    if pages:
        # 有页码但没有任何出版项时不该出现孤零零的 ": 45-52"
        if location:
            location += f": {pages}"
        else:
            location = pages

    doi = _clean(doc.doi)

    text = f"[{index}] {authors}{title}[{tag}]."
    if location:
        text += f" {location}."
    if doi:
        text += f" DOI: {doi}."
    return text


def _format_authors_gbt(authors: list[str] | None) -> str:
    names = [_clean(name) for name in (authors or []) if _clean(name)]
    if not names:
        return ""
    if len(names) > _MAX_AUTHORS:
        # 中文语境用「等」，西文用「et al.」；以第一条是否含空格判断
        if " " not in names[0]:
            # 「等」本身不带点，作者的终止句号仍要补
            return ", ".join(names[:_MAX_AUTHORS]) + ", 等. "
        # 「et al.」已自带句点，再补一个就成 "et al.."，GB/T 7714 里算错
        return ", ".join(names[:_MAX_AUTHORS]) + ", et al. "
    return ", ".join(names) + ". "


# ---------------- APA 7 ----------------


def _apa(doc) -> str:
    """`Family, G. (Year). Title. Venue. https://doi.org/xxx`"""
    authors = _format_authors_apa(doc.authors)
    year = _clean_year(doc.year) or "n.d."
    title = _clean(doc.title) or "（无题名）"
    venue = _clean(doc.venue)
    doi = _clean(doc.doi)

    text = f"{authors}({year}). {title}."
    if venue:
        text += f" {venue}."
    if doi:
        text += f" https://doi.org/{doi}"
    return text


def _format_authors_apa(authors: list[str] | None) -> str:
    names = [_clean(name) for name in (authors or []) if _clean(name)]
    if not names:
        return ""
    formatted: list[str] = []
    for name in names[:_MAX_AUTHORS * 2]:
        formatted.append(_apa_name(name))
    if len(names) > _MAX_AUTHORS * 2:
        return ", ".join(formatted) + ", et al. "
    if len(formatted) == 1:
        return formatted[0] + " "
    return ", ".join(formatted[:-1]) + ", & " + formatted[-1] + " "


def _apa_name(name: str) -> str:
    """`San Zhang` → `Zhang, S.`；中文名原样保留。"""
    parts = name.split()
    if len(parts) < 2:
        return name
    family = parts[-1]
    initials = " ".join(f"{part[0]}." for part in parts[:-1] if part)
    return f"{family}, {initials}"


# ---------------- IEEE ----------------


def _ieee(doc, index: int) -> str:
    """`[1] S. Zhang and Y. Li, "Title," Venue, 2024.`"""
    authors = _format_authors_ieee(doc.authors)
    title = _clean(doc.title) or "（无题名）"
    venue = _clean(doc.venue)
    year = _clean_year(doc.year)
    doi = _clean(doc.doi)

    text = f"[{index}] "
    if authors:
        text += f"{authors}, "
    tail = ", ".join(part for part in (venue, year) if part)
    # IEEE 规范里题名后的逗号在引号**内侧**（"Title," Venue），不是外侧
    if tail:
        text += f'"{title}," {tail}.'
    else:
        text += f'"{title}."'
    if doi:
        text += f" doi: {doi}."
    return text


def _format_authors_ieee(authors: list[str] | None) -> str:
    names = [_clean(name) for name in (authors or []) if _clean(name)]
    if not names:
        return ""
    converted = [_ieee_name(name) for name in names[:_MAX_AUTHORS]]
    if len(names) > _MAX_AUTHORS:
        return ", ".join(converted) + ", et al."
    if len(converted) == 1:
        return converted[0]
    return ", ".join(converted[:-1]) + " and " + converted[-1]


def _ieee_name(name: str) -> str:
    """`San Zhang` → `S. Zhang`；中文名原样。"""
    parts = name.split()
    if len(parts) < 2:
        return name
    family = parts[-1]
    initials = " ".join(f"{part[0]}." for part in parts[:-1] if part)
    return f"{initials} {family}"


# ---------------- MLA 9（Works Cited） ----------------


def _mla(doc) -> str:
    """`Zhang, San, and Yu Li. "Title." Venue, vol. 12, no. 3, 2024, pp. 45-52.`

    MLA 与 GB/T 7714 的两处关键差别：

    1. **作者是「姓, 名」且第一作者倒装，后续不倒装**（`Zhang, San, and Yu Li`）；
    2. 题名用引号（整篇用双引号，不斜体），卷期写 `vol. 12, no. 3`，
       页码写 `pp. 45-52`，年份放在**最后**。
    """
    authors = _format_authors_mla(doc.authors)
    title = _clean(doc.title) or "（无题名）"
    venue = _clean(doc.venue)
    year = _clean_year(doc.year)
    volume = _clean(getattr(doc, "volume", None))
    issue = _clean(getattr(doc, "issue", None))
    pages = _clean(getattr(doc, "pages", None))
    doi = _clean(doc.doi)

    text = f"{authors}“{title}.”" if authors else f"“{title}.”"
    # 出版项按 MLA 顺序：刊名, vol. X, no. Y, 年, pp. Z
    parts: list[str] = []
    if venue:
        parts.append(venue)
    if volume:
        parts.append(f"vol. {volume}")
    if issue:
        parts.append(f"no. {issue}")
    if year:
        parts.append(year)
    if pages:
        # MLA 用 `pp.`（多页）与 `p.`（单页）区分
        parts.append(f"{'pp.' if '-' in pages or ',' in pages else 'p.'} {pages}")
    if parts:
        text += " " + ", ".join(parts) + "."
    if doi:
        text += f" https://doi.org/{doi}."
    return text


def _format_authors_mla(authors: list[str] | None) -> str:
    """MLA：第一作者倒装（`Zhang, San`），其余正常（`Yu Li`），三作者以上加 `et al.`"""
    names = [_clean(name) for name in (authors or []) if _clean(name)]
    if not names:
        return ""
    first = _mla_first_name(names[0])
    if len(names) == 1:
        return f"{first}. "
    if len(names) > _MAX_AUTHORS:
        return f"{first}, et al. "
    rest = ", ".join(names[1:])
    # 两个作者用 `and`，三个用 `, and`
    joiner = ", and " if len(names) > 2 else ", and "
    return f"{first}{joiner}{rest}. "


def _mla_first_name(name: str) -> str:
    """`San Zhang` → `Zhang, San`；中文名原样（中文姓在前，无需倒装）。"""
    parts = name.split()
    if len(parts) < 2:
        return name
    family = parts[-1]
    given = " ".join(parts[:-1])
    return f"{family}, {given}"


# ---------------- Chicago（Bibliography, 作者-年份制） ----------------


def _chicago(doc) -> str:
    """`Zhang, San, and Yu Li. 2024. "Title." Venue 12 (3): 45-52.`

    Chicago 的 Bibliography 形态：作者 → 年份 → 题名 → 刊名 卷 (期): 页码。
    与 MLA 的差别主要是**年份紧跟作者**（作者-年份制），而不是放在最后。
    """
    authors = _format_authors_chicago(doc.authors)
    title = _clean(doc.title) or "（无题名）"
    venue = _clean(doc.venue)
    year = _clean_year(doc.year) or "n.d."
    volume = _clean(getattr(doc, "volume", None))
    issue = _clean(getattr(doc, "issue", None))
    pages = _clean(getattr(doc, "pages", None))
    doi = _clean(doc.doi)

    text = f"{authors}{year}. “{title}.”" if authors else f"{year}. “{title}.”"
    if venue:
        text += f" {venue}"
        if volume:
            text += f" {volume}"
        if issue:
            text += f" ({issue})"
        if pages:
            text += f": {pages}"
        text += "."
    elif pages:
        text += f" {pages}."
    if doi:
        text += f" https://doi.org/{doi}."
    return text


def _format_authors_chicago(authors: list[str] | None) -> str:
    """Chicago 与 MLA 的作者规则相同：第一作者倒装，其余正常，四人以上 `et al.`"""
    names = [_clean(name) for name in (authors or []) if _clean(name)]
    if not names:
        return ""
    first = _mla_first_name(names[0])
    if len(names) == 1:
        return f"{first}. "
    if len(names) > _MAX_AUTHORS:
        # Chicago 是「四人及以上用 et al.」，按本节常量取 3 更保守，且与其它格式一致
        return f"{first}, et al. "
    rest = ", ".join(names[1:])
    return f"{first}, and {rest}. "


# ---------------- BibTeX ----------------

def _bibtex(doc, *, key: str | None = None) -> str:
    """生成 @article 条目。

    `key` 由调用方传入（已做唯一性去重）；不传时才就地生成，仅用于单条调试场景。
    """
    title = _clean(doc.title) or "Untitled"
    year = _clean_year(doc.year) or "0000"
    if key is None:
        key = _bibtex_key(doc, year)
    fields: list[tuple[str, str]] = []

    authors = [n for n in (_clean(a) for a in (doc.authors or [])) if n]
    if authors:
        fields.append(("author", " and ".join(authors)))
    fields.append(("title", title))
    venue = _clean(doc.venue)
    if venue:
        fields.append(("journal", venue))
    fields.append(("year", year))
    doi = _clean(doc.doi)
    if doi:
        fields.append(("doi", doi))
    url = _clean(getattr(doc, "url", None))
    if url:
        fields.append(("url", url))

    body = ",\n".join(f"  {name} = {{{value}}}" for name, value in fields)
    return f"@article{{{key},\n{body}\n}}"


def _bibtex_key(doc, year: str) -> str:
    """`zhang2024laser` 形态：姓氏小写 + 年份 + 标题首个字母词。"""
    authors = [a for a in (doc.authors or []) if _clean(a)]
    if authors:
        first = authors[0].split()
        family = first[-1] if first else "anon"
    else:
        family = "anon"
    family = "".join(ch for ch in family.lower() if ch.isalnum()) or "anon"
    title = _clean(doc.title) or ""
    word = ""
    for token in title.split():
        cleaned = "".join(ch for ch in token.lower() if ch.isalnum())
        if cleaned:
            word = cleaned
            break
    return f"{family}{year}{word}"


# ---------------- 小工具 ----------------


def _clean(value: object) -> str | None:
    """去空白 + 解码 HTML 实体；空串归一为 None，避免下游拼出空括号。

    Crossref / Semantic Scholar 的 title / venue / 作者名常带 HTML 实体
    （`Materials &amp; Design`、`J. &lt;Test&gt;` 之类），不解码会原样进参考文献。
    改在这里而不是 `_to_record`：`_clean` 覆盖 title/authors/venue/doi 全部字段，
    是唯一的收敛点；`_bibtex_key` 用 `isalnum()` 过滤，实体解码前后生成的 key 不变。
    """
    if not isinstance(value, str):
        return None
    text = html.unescape(value).strip()
    return text or None


def _clean_year(value: object) -> str | None:
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip().isdigit():
        return value.strip()
    return None
