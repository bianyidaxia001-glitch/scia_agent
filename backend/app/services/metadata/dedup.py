"""去重与标签归一化（FR2.2）。

去重策略：
1. 有 DOI 时以归一化 DOI 为唯一键（跨排版、跨来源最可靠）；
2. 无 DOI 时退化为「归一化标题 + 年份」；
3. 键按上传者维度唯一（见 models/document.py 的唯一索引约束）。

## 硬同与软同（B3-9）

- **硬同**：上面 1/2 两条算出来的 `dedup_key` 一致（外加文件 sha256 一致）。
  同一份材料，命中即**跳过新建**，不重复入库。
- **软同**：标题高度相似但**不是同一份**（预印本 vs 正刊、加副标题、加「研究」）。
  命中只**标疑似**，照常入库 —— 因为自动合并会丢掉其中一个版本，
  而预印本与正式发表版在引用、页码、甚至结论上都可能不同。
  判定用 `plausible_extension` + `title_overlap`。

两者必须分开测（见 `tests/test_dedup_semantics.py`）：软同误判的代价是
「用户以为自己只有一篇、实际丢了两篇」，硬同漏判的代价是多一条重复记录。
后者能改，前者不能。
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


def list_to_search_text(items: list[str] | None, *, limit: int = 50) -> str:
    """作者 / 关键词的可检索编码（B3-8），形如 `|张三|李四|`。

    ## 与 `tags_to_text` 的两点差别

    1. **不转小写**：`authors_text` 的验收标准是「与 `authors` JSON 内容一致」，
       把 `Smith` 存成 `smith` 就不一致了。大小写不敏感由**查询侧**保证
       （`lower(authors_text) LIKE lower(:q)`），两边都小写就没有方言差异。
    2. **前后都补 `|`**：这样 `LIKE '%|张三|%'` 能精确匹配某个作者，
       不补的话「张三」会命中「张三丰」。
    """
    cleaned = [str(item).strip() for item in (items or []) if str(item).strip()]
    if not cleaned:
        return ""
    return "|" + "|".join(cleaned[:limit]) + "|"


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


#: 参与「扩展关系」判定的最短标题长度（归一化后字符数）。
#:
#: 三五个字的标题能「被包含」进太多东西：「致密度研究」几乎出现在本领域每篇
#: 中文文献的标题里，包含度轻松到 1.0。而真实重复的正题很少短于 8 个字符。
MIN_EXTENSION_LEN = 8

#: 长短标题的**长度比**上限。超过这个倍数就不是「加了个副标题」而是另一篇。
#:
#: 实测最长的真扩展是「英文正题 + 英文副标题」：38 → 68 字，比值 1.79；
#: 而两篇不同论文（Corporate Governance and Agency Cost 35 字 vs
#: Corporate Governance, Debt and Dividend… 约 90 字）比值 2.5，
#: 包含度却是 1.00。取 1.8 正好留下前者、剔掉后者。
MAX_LENGTH_RATIO = 1.8

#: 长短标题的**绝对长度差**上限（归一化字符数）。与 `MAX_LENGTH_RATIO` 是「或」关系。
#:
#: ## 为什么光有比值不够（B3-9 实测抓到的）
#:
#: 比值对**中文标题**太严：中文正题普遍 10–14 字，加一个 8–10 字的副标题，
#: 比值就冲到 1.8–1.9。真实例子：
#:
#: ```
#: 激光选区熔化致密度研究                      (11 字)
#: 激光选区熔化致密度研究：工艺窗口与缺陷控制    (20 字)   比值 1.82 → 被误挡
#: ```
#:
#: 这两条包含度 1.00，就是同一篇的两个版本。而英文因为基数长（30–60 字符），
#: 加副标题时比值往往还在 1.5 以内 —— 只看比值等于「只对英文友好」。
#:
#: 16 这个数：中文副标题常见 6–15 字，英文副标题常见 10–30 个字符，
#: 而上面那个 2.5 倍的英文假阳性差 55 个字，离得很远。两边都不敏感。
MAX_EXTENSION_GAP = 16

#: 标题分桶前缀长度。只有前缀相同的两条才进同一桶做精算。
#:
#: 取 4 是个折中：再短（2）桶太大、精算次数上去；再长（6）会漏掉
#: 「期刊名前缀不同」这类真实重复。与 `services/dedup_scan.py` 同一口径。
TITLE_BUCKET_PREFIX = 4


def plausible_extension(left_key: str, right_key: str) -> bool:
    """两个**已归一化**的标题长度差，是否像「一个标题是另一个的扩展」。

    ## 为什么包含度之外还需要这一条（真实数据给的教训）

    包含度对短标题太宽容：短标题的二元组大多是词内部的，而同一主题的长标题
    几乎必然包含这些词内部二元组。实测演示库里的反例：

    ```
    Corporate Governance and Agency Cost            (35 字)
    Corporate Governance, Debt and Dividend, and
      Agency Costs: A …                             (约 90 字)   包含度 1.00 → 判成同一篇
    ```

    这两篇是不同论文。包含度 1.00，但长度差 2.5 倍 —— **副标题不会比正题长一倍半**。

    ## 这条指标的已知漏报面

    长度接近、词面高度重叠的两篇不同论文（同一课题组换了个材料）仍会漏过来。
    这类只能靠人看 —— 所以界面上给了「不是重复」的忽略入口。

    ## 判据是「比值 或 绝对差」

    只看比值会系统性漏掉**中文**副标题（中文正题短，加个副标题比值就过 1.8）。
    两条都写出来见 `MAX_LENGTH_RATIO` / `MAX_EXTENSION_GAP` 的常量注释。

    ## 为什么参数是已归一化的 key

    调用方几乎都已经算过 `title_key`（分桶、SQL 比较都要用），再传原始标题
    等于让它重算一遍；而两条路径都归一化错一次的概率不为零，
    统一在边界做一次更稳。
    """
    left_len = len(left_key or "")
    right_len = len(right_key or "")
    shorter = min(left_len, right_len)
    longer = max(left_len, right_len)
    if shorter < MIN_EXTENSION_LEN:
        return False
    # 比值与绝对差取「或」：见 MAX_EXTENSION_GAP 的 docstring ——
    # 中文标题基数短，只看比值会系统性漏掉中文副标题。
    if longer / shorter <= MAX_LENGTH_RATIO:
        return True
    return longer - shorter <= MAX_EXTENSION_GAP


def title_bucket_range(key: str) -> tuple[str, str] | None:
    """给出「同桶标题」的索引范围 `[low, high)`，用于走 `title_key` 的 B-tree 索引。

    ## 为什么不用 `LIKE 'abcd%'`

    SQLite 的 `LIKE` 对 BINARY collation 的列**用不上索引**（除非 `PRAGMA
    case_sensitive_like` 且列是 TEXT 前缀索引），几千行的库上每次导入都全表扫。
    范围比较则可以直接走索引。

    上界用 `prefix + "\\uffff"`：UTF-8 里任何常用字符的编码都小于 `U+FFFF`，
    所以「所有以 prefix 开头的串」必然落在 `[prefix, prefix+"\\uffff")` 内。
    `title_key` 只保留 `[0-9a-z\\u4e00-\\u9fff]`，字符集远在 `U+FFFF` 之下。

    标题短于前缀长度时返回 `None` —— 这类标题本来就被 `plausible_extension`
    挡掉（`MIN_EXTENSION_LEN` 更大），没必要为它们扫库。
    """
    if len(key or "") < TITLE_BUCKET_PREFIX:
        return None
    prefix = key[:TITLE_BUCKET_PREFIX]
    return prefix, prefix + "\uffff"
