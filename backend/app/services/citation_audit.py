"""论断级引用审计（R9，2026-12-03）。

## 与 `review.validate_citations` 的分工

`review.validate_citations` 是**章节级**的：拿一整章的文字，看引用的 key
是否在库里、整章词项被引用片段的覆盖率够不够。它回答的是
「这一章有来源吗」。

本模块是**论断级**的：把答案切成句子，逐句判断
「这句话有引用吗」「它的内容真的出现在被引片段里吗」。
它回答的是「哪一句话没有来源」。

两者不重复：章节级给一个总分，论断级定位到具体句子 —— 后者才能
在界面上标出「这一句需要人工核实」而不是整页打一个「可溯源率 62%」。

## 三态判定

| 状态 | 含义 | 界面怎么提示 |
|---|---|---|
| `supported` | 有引用，且内容词被引用片段覆盖 ≥ 阈值 | 正常显示引用角标 |
| `unsupported` | 有引用，但内容对不上片段（引错了 / 模型自己编的） | 角标标红，提示「引用未支撑该论断」 |
| `orphan` | 有实质内容但**没有引用** | 提示「此句无来源」 |

## 为什么必须有 `orphan`

只查「引用的对不对」是不够的。模型最典型的幻觉形态不是「引错文献」，
而是**说了一堆但没有引用** —— 读者默认它来自检索结果。
这类句子在 key 级校验里根本不会出现（没有 key 可查），
所以必须由「这句话有实质内容吗」这一侧单独兜住。

## 哪些句子不算论断

不是所有句子都需要引用。以下豁免（否则整篇都是「无来源」）：

- 过短（< `MIN_CLAIM_CHARS`）—— 「如下：」「结论如下。」这类过渡句
- 疑问句 / 反问（`？?` 结尾）
- 明确标注为说明/建议/局限的（以「说明」「注意」「建议」「局限」开头）
- 列表项前的引导句（以 `：` 结尾且不含数字与动词性内容）
- 纯 Markdown 结构（`#`、`-`、`>`、`|` 开头且很短）

豁免规则宁可宽一点：**误报「无来源」会让用户不信任整个提示**，
比漏报更伤。所以只对「看起来像事实陈述」的句子判 orphan。
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from app.core.config import get_settings
from app.services import rag

logger = logging.getLogger(__name__)

# 与 review.py 保持一致的引用标记格式：`[K1]` / `[k12]`
CITATION_RE = re.compile(r"\[[Kk](\d+)\]")

# 一句话短于这个长度就不判 orphan —— 中文 8 字以下基本是过渡语
MIN_CLAIM_CHARS = 8

# 每句最多取多少词项做覆盖判断。太多会让长句永远达不到阈值，
# 太少则判得太松。30 与 MAX_SUPPORT_TERMS(200) 是不同量级：
# 那个是整章，这个是单句。
MAX_TERMS_PER_SENTENCE = 30

# 豁免前缀：这些句子的性质是「说明」而不是「论断」
_EXEMPT_PREFIXES = (
    "说明",
    "注",
    "注意",
    "建议",
    "局限",
    "提示",
    "免责",
    "以上",
    "综上",
    "因此",
    "所以",
    "接下来",
    "下面",
)
# 「综上」「因此」这类连接句常带结论，但结论本身也需要来源 ——
# 它们豁免的只是「没有实质内容」的那些（短句），长句仍要判定。

# 句子切分：中文句末标点 + 换行。**不切分号** —— 中文里分号常连接
# 同一论断的两半，切开会让两边都变成不完整句，覆盖率算不准。
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?])|\n+")

ClaimStatus = Literal["supported", "unsupported", "orphan"]


@dataclass
class ClaimCheck:
    """一句论断的审计结果。"""

    sentence: str
    keys: list[str] = field(default_factory=list)
    valid_keys: list[str] = field(default_factory=list)
    support_ratio: float | None = None
    status: ClaimStatus = "supported"

    def as_dict(self) -> dict[str, Any]:
        return {
            "sentence": self.sentence,
            "keys": self.keys,
            "valid_keys": self.valid_keys,
            "support_ratio": self.support_ratio,
            "status": self.status,
        }


@dataclass
class AnswerAudit:
    """整段答案的审计结果。"""

    claims: list[ClaimCheck] = field(default_factory=list)
    total_sentences: int = 0
    cited_sentences: int = 0
    orphan_sentences: int = 0
    unsupported_sentences: int = 0
    invalid_keys: list[str] = field(default_factory=list)

    @property
    def traceable_rate(self) -> float | None:
        """有来源的句子占比。

        分母是**被判为论断的句子数**（已排除过渡句），不是全部句子 ——
        否则一段满是小标题的回答会显得「可溯源率极低」。
        """
        if self.total_sentences == 0:
            return None
        ok = self.total_sentences - self.orphan_sentences - self.unsupported_sentences
        return round(ok / self.total_sentences, 4)

    def as_dict(self) -> dict[str, Any]:
        return {
            "total_sentences": self.total_sentences,
            "cited_sentences": self.cited_sentences,
            "orphan_sentences": self.orphan_sentences,
            "unsupported_sentences": self.unsupported_sentences,
            "traceable_rate": self.traceable_rate,
            "invalid_keys": self.invalid_keys,
            # 只回传有问题的句子，避免把整篇答案再传一份给前端
            "problems": [
                item.as_dict()
                for item in self.claims
                if item.status in ("orphan", "unsupported")
            ],
        }


def _is_exempt(sentence: str) -> bool:
    """这句不需要引用吗？判断依据见模块头「哪些句子不算论断」。"""
    text = sentence.strip()
    if len(text) < MIN_CLAIM_CHARS:
        return True
    # Markdown 结构行（标题 / 列表符 / 引用块），短的不算论断
    if text[0] in "#->|*" and len(text) < 40:
        return True
    # 疑问句：不是事实陈述
    if text.endswith(("？", "?")):
        return True
    # 说明/建议类
    stripped = text.lstrip("　 ·-—*")
    if any(stripped.startswith(prefix) for prefix in _EXEMPT_PREFIXES):
        # 「因此…」这类连接词开头的**长句**仍算论断 —— 结论也要有来源
        return len(text) < 30
    # 只由标点/符号组成
    if not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", text):
        return True
    return False


def _is_annotation(segment: str) -> bool:
    """这个片段是句末括号注解吗（`（依据片段 [K1]）` 这类）。

    判据：括号包裹，去掉引用标记与常见注解词后几乎不剩内容。
    只看形状不看语义 —— 真正的括号论断（如「（实验组 n=30）[K2]」）
    里会有数字/名词残留，不会被误判成注解。
    """
    text = segment.strip()
    if not text or text[0] not in "（(" or text[-1] not in "）)":
        return False
    if not CITATION_RE.search(text):
        return False  # 没有引用的括号内容不是「引用注解」，正常参与判定
    residue = CITATION_RE.sub("", text[1:-1])
    for word in ("依据片段", "依据", "见", "详见", "参考", "来源", "同上", "同前", "略"):
        residue = residue.replace(word, "")
    return len(residue.strip(" 　，,、.;；:：")) <= 2


def _split_sentences(text: str) -> list[str]:
    """切句并去掉空段。

    ## 为什么要合并「纯引用片段」

    按句末标点切分，`「…降低。[K1]」` 会切成两段：
    `「…降低。」` 和 `「[K1]」`。后者长度不足直接豁免，前者变成
    **无引用的论断** —— 明明引了，却判 orphan。

    中文书写习惯是「…降低[K1]。」（引号在句号前），但也有模型输出
    「…降低。[K1]」。两种都得支持，否则同一份答案的审计结果
    取决于模型的标点习惯。

    规则：如果一个片段去掉引用标记后**什么都不剩**，就并回上一句。
    """
    raw = [segment.strip() for segment in _SENTENCE_SPLIT.split(text or "")]
    merged: list[str] = []
    for segment in raw:
        if not segment:
            continue
        # 纯引用片段（可能连着好几个）：并回上一句
        if merged and CITATION_RE.sub("", segment).strip(" 　，,、.;；") == "":
            merged[-1] = f"{merged[-1]}{segment}"
            continue
        # 括号注解片段：`（依据片段 [K1]）` `（见 [K2]）` `（[K3]）`
        #
        # 提示词要求「每个论断后标注编号」，模型常写成句末的括号注解。
        # 按句号切分后它会单独成段，然后被当成一句「有引用但内容对不上」
        # 的论断 —— 内容是「依据片段」四个字，当然对不上任何文献。
        # 判据：以括号开头结尾，且去掉引用与常见注解词后基本不剩什么。
        if merged and _is_annotation(segment):
            merged[-1] = f"{merged[-1]}{segment}"
            continue
        merged.append(segment)

    # ---- 句首的引用标记归上一句 ----
    #
    # 模型常见输出 `「…降低。[K1] 另一方面…」`：句号在前、引用在后，
    # 但 `[K1]` 语义上标注的是**前一句**。
    #
    # 只在「上一句完全没有引用」时才搬 —— 若上一句已有 `[K2]`，
    # 这个 `[K1]` 更可能是给后面那句的（如「如[K1]所述，…」）。
    # 这个条件把误搬的概率压到很低，代价是极少数情况归属不准，
    # 但比「整句被判 orphan」要接近事实。
    for index in range(1, len(merged)):
        match = re.match(r"^((?:\[[Kk]\d+\]\s*)+)", merged[index])
        if not match:
            continue
        previous = merged[index - 1]
        if CITATION_RE.search(previous):
            continue  # 上一句已有引用，不搬
        merged[index - 1] = f"{previous}{match.group(1).strip()}"
        merged[index] = merged[index][match.end():].strip()

    return [item for item in merged if item]


def _support_ratio(sentence: str, snippets: str) -> float | None:
    """句子内容词被引用片段覆盖的比例。

    `None` 表示这句话没有可判定的词项（如纯数字、纯英文缩写）——
    此时不做判断，按「通过」处理，避免因无法判定而误报。
    """
    body = CITATION_RE.sub(" ", sentence)
    terms = rag.tokenize(body)[:MAX_TERMS_PER_SENTENCE]
    if not terms:
        return None
    haystack = snippets.lower()
    covered = sum(1 for term in terms if term in haystack)
    return round(covered / len(terms), 4)


def audit_answer(
    text: str,
    registry: dict[str, dict],
    *,
    threshold: float | None = None,
) -> AnswerAudit:
    """逐句审计。

    `registry` 是 `{key: {"snippet": ..., ...}}`，与 `qa._citation` /
    `review` 用的是同一份结构。
    """
    settings = get_settings()
    limit = threshold if threshold is not None else settings.CITATION_SUPPORT_THRESHOLD
    audit = AnswerAudit()
    invalid: set[str] = set()

    for sentence in _split_sentences(text):
        if _is_exempt(sentence):
            continue

        audit.total_sentences += 1
        keys = [f"K{number}" for number in CITATION_RE.findall(sentence)]
        # 去重且保序
        keys = list(dict.fromkeys(keys))
        valid = [key for key in keys if key in registry]
        invalid.update(key for key in keys if key not in registry)

        check = ClaimCheck(sentence=sentence, keys=keys, valid_keys=valid)

        if not keys:
            check.status = "orphan"
            audit.orphan_sentences += 1
            audit.claims.append(check)
            continue

        audit.cited_sentences += 1

        if not valid:
            # 引用的 key 全都不在库里 —— 等同于没引用，但要能区分原因
            check.status = "unsupported"
            audit.unsupported_sentences += 1
            audit.claims.append(check)
            continue

        snippets = " ".join(
            str(registry[key].get("snippet") or "") for key in valid if key in registry
        )
        check.support_ratio = _support_ratio(sentence, snippets)

        if check.support_ratio is None or check.support_ratio >= limit:
            check.status = "supported"
        else:
            check.status = "unsupported"
            audit.unsupported_sentences += 1

        audit.claims.append(check)

    audit.invalid_keys = sorted(invalid, key=lambda item: int(item[1:]))
    return audit
