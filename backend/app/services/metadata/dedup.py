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


#: 标题"扩展关系"的判定阈值。含义见 `title_overlap`。
#:
#: 0.95 不是拍的，是从演示库的真实数据里量出来的（见下方"为什么不用相似度"）：
#: 真阳性的最低值 0.985，假阳性的最高值 0.891 —— 中间有一段明显的空隙。
TITLE_OVERLAP_THRESHOLD = 0.95


def _bigrams(value: str) -> set[str]:
    """把归一化标题切成字符二元组。

    为什么用二元组而不是分词：这里处理的是**中英文混排的书目标题**，
    分词器要么只认中文、要么只认英文，而标题里「LPBF 成形件致密度」这种混排
    在两种分词器下都切得很糟。字符二元组不依赖词典，对中文有效，
    对英文也能用（"laser" → la/as/se/er）。

    单字标题（长度 1）返回自身，否则会得到空集、与任何标题都「完全不同」。
    """
    if len(value) < 2:
        return {value} if value else set()
    return {value[i : i + 2] for i in range(len(value) - 1)}


def title_overlap(left: str | None, right: str | None) -> float:
    """两个标题的**包含度**（0~1）：短标题的二元组有多大比例出现在长标题里。

    ## 为什么不是"相似度"

    第一版用的是 Dice 相似度（`2|A∩B| / (|A|+|B|)`，也是 Jaccard 的常见替代），
    阈值 0.85。在演示库 198 篇上实测 —— **报出来的两组全是误报**：

    ```
    误报 1（三篇不同论文被判成一组）
      Microstructures and electrical and mechanical properties of
        Cu-Cr alloys fabricated by selective laser melting          ← 铜铬合金
      Microstructure and mechanical properties of
        pure titanium models fabricated by selective laser melting  ← 纯钛
      Microstructure and mechanical properties of
        AlCoCrFeMnNi HEAs fabricated by selective laser melting     ← 高熵合金
      Dice = 0.857 / 0.838
    ```

    成因不是"阈值低了一点"，而是**指标选错了**：这三篇共享一长串工艺套话
    （`fabricated by selective laser melting`），二元组集合被这串尾巴占满，
    而真正的区别词（Cu-Cr / titanium / HEAs）只占几个二元组。
    Dice 对"共有多少"敏感，对"差在哪"不敏感。

    ## 包含度为什么能分开

    真实的重复形态不是"整体差不多"，而是**一个标题是另一个的扩展**：
    多一个副标题、结尾加「研究」、期刊加的前缀。这时短标题的二元组**几乎全部**
    能在长标题里找到 —— 包含度接近 1。而上面那三篇是**等长位置的替换**，
    谁也包含不了谁。

    同一批真实数据上的实测（括号内为包含度）：

    | 真重复 | 值 | 误报 | 值 |
    |---|---|---|---|
    | 预印本 vs 正刊（词序、单复数变化） | 0.985 | Cu-Cr vs 纯钛 | 0.891 |
    | 加「研究」 | 1.000 | 纯钛 vs 高熵合金 | 0.851 |
    | 中文加副标题 | 1.000 | 同实验室不同材料 | 0.562 |
    | 英文加副标题 | 1.000 | 同系列不同主题 | 0.231 |

    真阳性最低 0.985、假阳性最高 0.891，中间是空的 —— 阈值落在哪都不敏感，
    取 0.95 是给两边都留了余量。

    ## 这条指标的已知漏报面

    **长标题中间错一个字**会漏（错字毁掉两个二元组，10 字标题就掉到 0.78）。
    接受这个漏报，因为：这类重复通常连 PDF 都一样，会被 `file_sha256` 抓到；
    而误报的代价是**用户合掉两篇不同论文**，不可撤销。
    **宁可漏报，不可误报** —— 这是这个模块唯一的价值排序。

    ## 为什么先归一化

    直接比原串会被全角/半角、标点、大小写干扰：「LPBF 成形件」与「lpbf成形件」
    是同一篇，但字符二元组差别很大。`title_key` 已经做过这层归一化。
    """
    left_key = title_key(left)
    right_key = title_key(right)
    if not left_key or not right_key:
        return 0.0
    if left_key == right_key:
        return 1.0
    left_grams = _bigrams(left_key)
    right_grams = _bigrams(right_key)
    if not left_grams or not right_grams:
        return 0.0
    return round(len(left_grams & right_grams) / min(len(left_grams), len(right_grams)), 4)
