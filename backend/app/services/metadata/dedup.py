"""去重与标签归一化（FR2.2）。

去重策略：
1. 有 DOI 时以归一化 DOI 为唯一键（跨排版、跨来源最可靠）；
2. 无 DOI 时退化为「归一化标题 + 年份」；
3. 键按上传者维度唯一（见 models/document.py 的唯一索引约束）。
"""

import re

_DOI_PREFIX_RE = re.compile(r"^\s*(?:https?://(?:dx\.)?doi\.org/|doi\s*[:：]\s*)", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")

MAX_TAG_LENGTH = 32
MAX_TAGS = 20


def normalize_doi(raw: str | None) -> str | None:
    """归一化 DOI：去前缀、去空白、转小写。"""
    if raw is None:
        return None
    value = _DOI_PREFIX_RE.sub("", raw).strip().strip(".")
    value = value.split()[0] if value.split() else ""
    return value.lower() or None


def title_key(title: str | None) -> str:
    """标题归一化：仅保留字母数字与中日韩字符，便于不同排版间比对。"""
    if not title:
        return ""
    return _NON_ALNUM_RE.sub("", title.lower())


def build_dedup_key(*, doi: str | None, title: str | None, year: int | None) -> str:
    """构造去重键。"""
    normalized_doi = normalize_doi(doi)
    if normalized_doi:
        return f"doi:{normalized_doi}"
    return f"title:{title_key(title)}|{year if year is not None else ''}"


def normalize_tags(tags: list[str] | None) -> list[str]:
    """归一化标签：去空白、去重（忽略大小写）、限制数量与长度，保留输入顺序。"""
    if not tags:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for raw in tags:
        tag = (raw or "").strip()[:MAX_TAG_LENGTH]
        if not tag:
            continue
        key = tag.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(tag)
        if len(result) >= MAX_TAGS:
            break
    return result


def tags_to_text(tags: list[str] | None) -> str:
    """把标签数组编码为可检索文本（形如 "|tag1|tag2|"）。

    用这种形式而非 JSON 包含运算，是为了在 SQLite（测试）与 PostgreSQL（生产）
    上使用同一条 LIKE 条件，避免方言差异导致的过滤行为不一致。
    """
    normalized = normalize_tags(tags)
    if not normalized:
        return ""
    return "|" + "|".join(tag.lower() for tag in normalized) + "|"


def tag_search_pattern(tag: str) -> str:
    """构造单个标签的匹配模式。"""
    return f"%|{tag.strip().lower()}|%"
