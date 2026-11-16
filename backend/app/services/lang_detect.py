"""原文语言检测——决定翻译方向。

## 为什么需要这个

原来前后端都写死 `en2zh`。但库里 198 篇文献里有 107 篇是**金融中文文献**
（《财经理论研究》等），对中文文献做英译中，模型基本是「把中文复述一遍」——

实测：一篇中文论文翻完，左右两栏文字几乎一样。演示时看起来像功能坏了，
其实是方向错了。

## 判据：汉字占「有效字符」的比例

不用 langdetect 之类的库：它们要额外依赖、对短文本不稳、还会在
「中文里夹大量英文缩写」的学术摘要上反复横跳。

这里只需要区分「中文」和「英文」两档，用汉字比例足够：

| 文本 | 汉字比例 | 判定 |
|---|---|---|
| 纯中文摘要 | ~0.95 | zh |
| 中文夹英文术语（ESG、DID、LPBF） | ~0.75 | zh |
| 英文摘要夹中文刊名 | ~0.05 | en |
| 纯英文 | 0 | en |

## 为什么阈值定 0.15 这么低

学术摘要里常见大段英文缩写与公式（「本文采用 DID 模型，N=3,847」），
汉字比例会被压低。宁可把「英文夹一点中文」误判成中文（方向变 zh2en，
对英文文献做中译英——结果一样没用），也不要把真正的中文文献判成英文
（那才是演示时最刺眼的问题）。

所以阈值偏向「容易判成中文」。
"""

from __future__ import annotations

#: 汉字 Unicode 区间。
#:
#: 只算基本区（4E00–9FFF）与扩展 A（3400–4DBF）。
#: 扩展 B 及以后是生僻字，学术文本里几乎不出现，算了也没意义。
_CJK_RANGES = ((0x4E00, 0x9FFF), (0x3400, 0x4DBF))

#: 汉字占有效字符的比例超过这个值就判中文。
#: 0.15 是偏低的值，理由见模块 docstring —— 宁可误判成中文。
CJK_RATIO_THRESHOLD = 0.15

#: 文本太短时不判（少于这么多有效字符直接返回 unknown）。
#: 「参考文献」四个字全是汉字，但那是标题不是正文，判成中文会误导。
MIN_CHARS_TO_DETECT = 40


def count_cjk(text: str) -> int:
    """数出文本里的汉字个数。"""
    return sum(1 for ch in text if any(lo <= ord(ch) <= hi for lo, hi in _CJK_RANGES))


def effective_chars(text: str) -> int:
    """有效字符数：去掉空白后的长度。

    为什么去掉空白：英文段落靠空格分词，空格能占到 15%—20%；
    不去掉的话同样的内容，英文分母更大、汉字比例被稀释，
    会让「中文夹英文」的文本更容易被判成英文。
    """
    return sum(1 for ch in text if not ch.isspace())


def detect_language(text: str) -> str:
    """判 `zh` / `en` / `unknown`。

    `unknown` 表示「字符太少，判不出来」——调用方应退回默认方向，
    不要因为一个标题就整体切成 zh2en。
    """
    total = effective_chars(text)
    if total < MIN_CHARS_TO_DETECT:
        return "unknown"
    ratio = count_cjk(text) / total
    return "zh" if ratio >= CJK_RATIO_THRESHOLD else "en"


def suggest_direction(text: str) -> str:
    """建议翻译方向：中文原文 → `zh2en`，其余 → `en2zh`。

    判不出来时（文本太短）返回 `en2zh`：库里多数是要读的外文文献，
    默认按「英译中」最符合主场景。
    """
    return "zh2en" if detect_language(text) == "zh" else "en2zh"


def cjk_ratio(text: str) -> float:
    """汉字占比，0—1。给日志和接口回显用，便于排查「为什么方向是这样」。"""
    total = effective_chars(text)
    if total == 0:
        return 0.0
    return round(count_cjk(text) / total, 3)
