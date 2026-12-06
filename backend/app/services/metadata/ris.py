"""RIS 导入（B3-7）：EndNote / 知网 / 万方 的导出格式。

## RIS 是什么

一种很老的纯文本题录格式，每行 `XX  - 值`（两个字母、两个空格、减号、空格），
`TY` 开头、`ER` 结尾。它是**目前唯一被主流中文数据库都支持**的导出格式：
知网、万方、维普都提供 RIS，EndNote / Zotero / NoteExpress 也都吃它。

所以这里不做「知网专用解析器」，只做 RIS —— 三家的差异都在
「给了哪些字段」上，字段名是同一套。

## 三个真实的坑

### 1. 编码：中文 RIS 常常是 GBK

知网导出的 .ris 在中文 Windows 上默认 GBK。直接 `decode("utf-8")` 会得到
一串替换字符（`\ufffd`），标题全毁，而**文件本身是好的**。
`decode_import_bytes` 因此按「UTF-8 BOM → UTF-8 严格 → GB18030 → 替换」的顺序试。

为什么是 GB18030 而不是 GBK：GB18030 是 GBK 的超集（多了四字节区），
能解 GBK 的全部内容且不会更差。中文 Windows 的默认代码页其实就是 GB18030 的近似。

### 2. 续行：长摘要会折行

真实的 RIS 里，超长的 `AB` 会折成多行，续行**不以字段标记开头**。
不拼回去的话摘要只剩第一行，关键词被截断。

### 3. `ER` 可能缺失

EndNote 导出的最后一条常常没有 `ER`。只按 `ER` 切分记录会丢掉最后一条 ——
而「导 10 条只进 9 条」这种缺陷，用户要数很久才发现。
这里用「新的 `TY` 也是一条记录的开始」兜底。

## 字段映射的取舍

- **作者**：`AU  - Smith, John` → `John Smith`（与 BibTeX 同一口径，见
  `bibtex.split_authors`）。中文姓名没有逗号，原样保留。
- **期刊**：`JO`（全名）优先于 `T2`（缩写）与 `JA`（缩写）。GB/T 7714 要全名。
- **页码**：`SP` + `EP` 拼成 `45-52`。只有一个时就用它（有的库把整段写进 SP）。
- **年份**：`PY`（出版年）优先，其次 `Y1`。值可能是 `2024///` 或 `2024/05/12`，
  统一取前四位数字。
"""

from __future__ import annotations

import re

from app.services.metadata.bibtex import split_authors
from app.services.metadata.types import PaperMetadata

#: 行格式：`XX  - 值`。实际文件里空格数不统一（1~3 个都见过），标记也偶有小写。
_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9])\s{1,3}-\s?(.*)$")

#: 取年份：值为 `2024` / `2024/05/12` / `2024///` / `2024, 5`。
_YEAR_RE = re.compile(r"(\d{4})")

#: 识别 RIS 内容：出现 `TY  - ` 或 `ER  - ` 就算。
#:
#: 用于 `.txt` 上传时的格式嗅探 —— 用户把知网导出的 ris 存成 `.txt` 很常见。
_SNIFF_RE = re.compile(r"^\s*(TY|ER)\s{1,3}-\s*", re.MULTILINE)

#: RIS 里表示「这是期刊」的类型码。其余都当会议/其它处理（不影响 `venue` 取值）。
_JOURNAL_TYPES = {"JOUR", "JFULL", "EJOUR", "MGZN", "NEWS"}


def looks_like_ris(text: str) -> bool:
    """粗判一段文本是不是 RIS。

    只看有没有 `TY  - ` / `ER  - ` 这两行 —— BibTeX 里不会有它们，
    而 RIS 里必有其一（`TY` 在开头，`ER` 在结尾）。
    """
    return bool(_SNIFF_RE.search(text or ""))


def decode_import_bytes(raw: bytes) -> str:
    """解码上传的文本文件。**不要直接用 `decode("utf-8")`**（见模块 docstring）。

    SQLite / Python 的细节：`utf-8-sig` 会顺手吃掉 BOM，而普通 `utf-8`
    会把 BOM 留成 `\\ufeff` 开头 —— 那个字符肉眼看不见，却会让
    `TY` 行匹配失败（正则的 `^` 前面多了一个字符），表现为「整份文件解析出 0 条」。
    """
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("gb18030")
    except UnicodeDecodeError:
        # 到这一步文件本身有问题（二进制混进来 / 多种编码拼接）。
        # **用 gb18030 替换而不是 utf-8 替换**：已经确定它不是合法 UTF-8，
        # 再用 utf-8 解只会得到满屏替换字符 —— 而 gb18030 能保住其中大部分中文。
        return raw.decode("gb18030", errors="replace")


def _split_records(text: str) -> list[list[tuple[str, str]]]:
    """切成「记录列表」，每条记录是 `(字段名, 值)` 的序列。

    同时处理续行（不以标记开头的行拼回上一字段）。
    """
    records: list[list[tuple[str, str]]] = []
    current: list[tuple[str, str]] = []
    last_field: str | None = None

    for raw_line in (text or "").splitlines():
        match = _LINE_RE.match(raw_line)
        if match is None:
            stripped = raw_line.strip()
            if stripped and last_field is not None and current:
                # 续行：接上一字段。用空格拼而不是换行 —— 拼接后要进单个文本框
                tag, value = current[-1]
                current[-1] = (tag, f"{value} {stripped}".strip())
            continue

        tag = match.group(1).upper()
        value = match.group(2).strip()

        if tag == "TY":
            # 没写 ER 的上一条在这里收尾
            if current:
                records.append(current)
            current = [(tag, value)]
            last_field = tag
            continue

        if tag == "ER":
            if current:
                records.append(current)
            current = []
            last_field = None
            continue

        if not current:
            # 记录外的字段（文件头注释之类），忽略
            last_field = None
            continue

        current.append((tag, value))
        last_field = tag

    if current:
        records.append(current)
    return records


def _first(fields: dict[str, list[str]], *tags: str) -> str:
    """按顺序取第一个非空值。"""
    for tag in tags:
        for value in fields.get(tag, []):
            if value.strip():
                return value.strip()
    return ""


def _all(fields: dict[str, list[str]], *tags: str) -> list[str]:
    """取某个字段的全部值（作者、关键词会重复出现）。"""
    values: list[str] = []
    for tag in tags:
        values.extend(item.strip() for item in fields.get(tag, []) if item.strip())
    return values


def _parse_year(raw: str) -> int | None:
    """从 `2024` / `2024/05/12` / `2024///` 里取年份。

    范围校验放在这里而不是交给 schema：RIS 里偶尔出现 `0000` / `9999`
    这种占位值，直接存进去会让「按年份排序」出现一个 9999 年在最前面。
    """
    match = _YEAR_RE.search(raw or "")
    if match is None:
        return None
    year = int(match.group(1))
    return year if 1800 <= year <= 2100 else None


def _parse_pages(fields: dict[str, list[str]]) -> str | None:
    """`SP` + `EP` → `45-52`。

    只给 `SP` 时原样用它：有的库把整段页码写进 `SP`（`SP  - 45-52`），
    这时再拼 `EP` 就是空的，拼出 `45-52-` 反而错。
    """
    start = _first(fields, "SP")
    end = _first(fields, "EP")
    if start and end:
        return f"{start}-{end}"
    return start or end or None


def _parse_record(pairs: list[tuple[str, str]]) -> PaperMetadata | None:
    """一条记录 → `PaperMetadata`。**没有标题就返回 None**（与 BibTeX 一致）。"""
    fields: dict[str, list[str]] = {}
    for tag, value in pairs:
        # 压缩内部连续空白：RIS 里常见制表符与多空格混排
        cleaned = " ".join(value.split())
        fields.setdefault(tag, []).append(cleaned)

    title = _first(fields, "TI", "T1", "CT")
    if not title:
        # 没有标题的条目无法入库（`documents.title` 非空），也不该硬造一个
        return None

    authors = split_authors(" and ".join(_all(fields, "AU", "A1")))
    year = _parse_year(_first(fields, "PY", "Y1", "DA"))
    # JO 是全名，T2 / JA 是缩写；BT 是会议录名。GB/T 7714 要全名
    venue = _first(fields, "JO", "JF", "T2", "JA", "BT") or None

    confidence = 0.85 if (authors and year) else 0.6

    return PaperMetadata(
        title=title,
        authors=authors,
        year=year,
        venue=venue,
        doi=_first(fields, "DO", "DI") or None,
        abstract=_first(fields, "AB", "N2") or None,
        # 关键词：`KW` 是 RIS 标准；知网用 `K1`，部分库用 `DE`。
        # 三个都收 —— 少收一个的表现是「导进来有标题没关键词」，不容易发现
        keywords=_all(fields, "KW", "K1", "DE"),
        url=_first(fields, "UR", "L1", "L2") or None,
        # 卷 / 期 / 页（B3-8 的列）：RIS 全都有，别浪费
        volume=_first(fields, "VL") or None,
        issue=_first(fields, "IS") or None,
        pages=_parse_pages(fields),
        publisher=_first(fields, "PB") or None,
        confidence=confidence,
    ).cleaned()


def parse_ris(text: str) -> list[PaperMetadata]:
    """解析 RIS 文本，返回全部条目；没有标题的条目被跳过。

    跳过而不是报错：真实导出文件里常混着「笔记」「附件」这类没有标题的记录，
    为此整份拒绝会让人以为格式不支持。
    """
    results: list[PaperMetadata] = []
    for pairs in _split_records(text):
        parsed = _parse_record(pairs)
        if parsed is not None:
            results.append(parsed)
    return results
