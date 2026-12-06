"""BibTeX 解析（FR2.1）。

自研最小解析器，覆盖文献管理软件（Zotero / EndNote / JabRef）导出的常见形态：
- @article / @inproceedings / @book / @misc 等任意条目类型；
- 字段值支持 {花括号}、"双引号" 与裸值三种写法，支持一层嵌套花括号；
- 多作者以 and 分隔，"Last, First" 形式归一化为 "First Last"。
"""

import re

from app.services.metadata.dedup import normalize_doi
from app.services.metadata.types import PaperMetadata

_ENTRY_TYPE_RE = re.compile(r"@([A-Za-z]+)\s*\{")
_FIELD_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9_-]*)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|([^,\n}]+))",
    re.DOTALL,
)
_BRACES_RE = re.compile(r"[{}]")
_YEAR_RE = re.compile(r"(19|20)\d{2}")

# 条目类型 -> 期刊/会议字段优先级
_VENUE_FIELDS = ("journal", "booktitle", "journaltitle", "conference", "publisher", "institution")


def _iter_entries(text: str) -> list[str]:
    """按花括号配平切分出每个 @ 条目（忽略引号内的花括号）。"""
    entries: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        at = text.find("@", index)
        if at == -1:
            break
        brace = text.find("{", at)
        if brace == -1:
            break
        # 跳过 % 注释行上的 @
        line_start = text.rfind("\n", 0, at) + 1
        if text[line_start:at].lstrip().startswith("%"):
            index = brace + 1
            continue

        depth = 0
        in_quote = False
        cursor = brace
        while cursor < length:
            char = text[cursor]
            if char == '"' and text[cursor - 1] != "\\":
                in_quote = not in_quote
            elif not in_quote:
                if char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        break
            cursor += 1
        if cursor >= length:
            break
        entries.append(text[at : cursor + 1])
        index = cursor + 1
    return entries


def _parse_entry(entry: str) -> PaperMetadata | None:
    type_match = _ENTRY_TYPE_RE.match(entry)
    if type_match is None:
        return None
    entry_type = type_match.group(1).lower()

    fields: dict[str, str] = {}
    for match in _FIELD_RE.finditer(entry[type_match.end() :]):
        name = match.group(1).lower()
        value = match.group(2) or match.group(3) or match.group(4) or ""
        fields[name] = _BRACES_RE.sub("", value).strip()

    if entry_type == "comment" and not fields:
        return None

    title = fields.get("title") or None

    year: int | None = None
    raw_year = fields.get("year") or fields.get("date") or ""
    year_match = _YEAR_RE.search(raw_year)
    if year_match:
        year = int(year_match.group(0))

    venue = None
    for key in _VENUE_FIELDS:
        if fields.get(key):
            venue = fields[key]
            break

    authors = split_authors(fields.get("author", ""))
    keywords = [
        item.strip() for item in re.split(r"[,;]", fields.get("keywords", "")) if item.strip()
    ]

    if not title and not authors:
        return None

    # BibTeX 为半结构化文本：标题+作者+年份齐备时置信度较高
    confidence = 0.7 if (title and authors and year) else 0.5

    return PaperMetadata(
        title=title,
        authors=authors,
        year=year,
        venue=venue,
        doi=normalize_doi(fields.get("doi")),
        abstract=fields.get("abstract") or None,
        keywords=keywords,
        url=fields.get("url") or None,
        # 卷 / 期 / 页（B3-8）：BibTeX 的字段名就是 volume / number / pages，
        # 注意「期」在 BibTeX 里叫 number，不是 issue。
        volume=fields.get("volume") or None,
        issue=fields.get("number") or fields.get("issue") or None,
        pages=fields.get("pages") or None,
        publisher=fields.get("publisher") or None,
        confidence=confidence,
    ).cleaned()


def split_authors(raw: str) -> list[str]:
    """拆分作者；"Last, First" 归一化为 "First Last"。

    公开（B3-7）：RIS 与 BibTeX 的作者处理必须同一口径 —— 两处各写一份的话，
    同一批文献从 .bib 和 .ris 导进来会出现「张三」与「Zhang, San」两种写法。
    """
    if not raw:
        return []
    authors: list[str] = []
    for chunk in re.split(r"\s+and\s+", raw, flags=re.IGNORECASE):
        name = " ".join(chunk.split())
        if not name:
            continue
        if "," in name:
            last, _, first = name.partition(",")
            name = f"{first.strip()} {last.strip()}".strip()
        authors.append(name)
    return authors


#: 旧名别名：`services/sources/citations.py` 里另有一个同名私有函数，
#: 这里保留别名以防外部脚本引用过。
_split_authors = split_authors


def parse_bibtex(text: str) -> list[PaperMetadata]:
    """解析 BibTeX 文本，返回全部条目；无法识别的条目被跳过。"""
    results: list[PaperMetadata] = []
    for entry in _iter_entries(text):
        parsed = _parse_entry(entry)
        if parsed is not None:
            results.append(parsed)
    return results
