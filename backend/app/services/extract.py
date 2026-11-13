"""文献内容抽取（菜单 #6 实验对比右栏、#1 选题依据 共用）。

## 输入的真实形态（先看清再动手）

演示库 `data/scia_demo.sqlite3` 里 86 篇文献、254 个分块，**全部 `source='metadata'`**：
分块内容是「标题 + 作者 + 来源 + 年份 + 摘要 + 中文摘要 + 关键词」的 800 字切片，
**没有正文，没有实验结果表格，没有 PDF 原文**（`documents.file_key` 全为空）。

这带来两个直接后果：
1. 想「从分块里抽实验数据」基本抽不到——摘要里偶尔有定性结论（"显著提高耐蚀性"），
   但很少有成对的数值（"420 MPa"）。
2. 抽不到时必须**如实返回空**，让前端显示「该文献未提取到可比数值」，
   而不是让模型顺着摘要编一个数出来。编出来的数字一旦进了对比表，答辩现场被问
   "这个 420 是文献哪一页的"就答不上来。

因此本模块的设计原则：**宁可空，不可编**。
每个抽出的数值都带 `source_chunk_id` 和 `quote` 原文片段，前端可点开核对。

## 抽取为什么不直接上大模型

有两条路径：
- **规则抽取**（本模块主路径）：正则找 `数字 + 单位`，配合指标词表定位。快、免费、可复现、
  结果稳定，且能拿到精确的原文位置。
- **模型抽取**（`extract_with_llm`）：给摘要让模型判断"这里面有没有可比数值"。
  慢、花钱、结果有随机性。

演示库里分块几乎都是摘要，规则能覆盖大部分"有没有数值"的判断，
所以默认走规则；模型路径留给"摘要里是定性描述、需要判断能否换算成可比指标"的场景，
由调用方显式指定。5 天工期内这也更安全——模型不可用时功能不会整体挂掉。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.services.llm_json import extract_structured

# ---------- 指标词表 ----------
# 只收材料/物联网这两个方向的常见指标。加指标就往这里加，不要散落在各处代码里。
# 每个条目：(规范名, 单位候选, 同义词)
_METRIC_LEXICON: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "抗拉强度",
        ("MPa", "GPa"),
        ("tensile strength", "uts", "ultimate tensile", "抗拉强度", "抗张强度"),
    ),
    (
        "屈服强度",
        ("MPa", "GPa"),
        ("yield strength", "yield stress", "屈服强度", "屈服应力"),
    ),
    (
        "延伸率",
        ("%",),
        ("elongation", "ductility", "延伸率", "伸长率", "断后伸长率"),
    ),
    (
        "硬度",
        ("HV", "HRC", "HB", "Hv"),
        ("hardness", "microhardness", "维氏硬度", "洛氏硬度", "硬度"),
    ),
    (
        "弹性模量",
        ("GPa", "MPa"),
        ("elastic modulus", "young's modulus", "弹性模量", "杨氏模量"),
    ),
    (
        "密度",
        ("g/cm3", "kg/m3", "g·cm-3"),
        ("density", "密度"),
    ),
    (
        "孔隙率",
        ("%",),
        ("porosity", "孔隙率", "气孔率"),
    ),
    (
        "相对密度",
        ("%",),
        # 「致密度」是增材制造领域对 relative density 最常用的中文说法，
        # 不补这个同义词，用户填「致密度」永远匹配不上文献里的 relative density。
        ("relative density", "相对密度", "致密度", "致密化程度"),
    ),
    (
        "表面粗糙度",
        ("μm", "um", "Ra"),
        ("roughness", "surface roughness", "粗糙度", "表面粗糙度"),
    ),
    (
        "腐蚀电位",
        ("mV", "V"),
        ("corrosion potential", "e_corr", "腐蚀电位"),
    ),
    (
        "腐蚀电流密度",
        ("μA/cm2", "A/cm2", "uA/cm2"),
        ("corrosion current", "i_corr", "腐蚀电流密度"),
    ),
    (
        "耐蚀性等级",
        ("",),
        ("corrosion resistance", "耐蚀性", "耐腐蚀性"),
    ),
    (
        "激光功率",
        ("W", "kW"),
        ("laser power", "激光功率"),
    ),
    (
        "扫描速度",
        ("mm/s", "m/s", "mm·s-1"),
        ("scan speed", "scanning speed", "扫描速度"),
    ),
    (
        "层厚",
        ("μm", "um", "mm"),
        ("layer thickness", "层厚", "铺粉层厚"),
    ),
    (
        "道间距",
        ("μm", "um", "mm"),
        ("hatch spacing", "scan spacing", "道间距", "扫描间距"),
    ),
    (
        "缺陷率",
        ("%",),
        ("defect rate", "defect density", "缺陷率", "缺陷密度"),
    ),
    (
        "准确率",
        ("%",),
        ("accuracy", "准确率", "精度"),
    ),
    (
        "召回率",
        ("%",),
        ("recall", "召回率"),
    ),
    (
        "F1",
        ("",),
        ("f1-score", "f1 score", "f1值"),
    ),
)

# 「数字 + 单位」的正则。允许 4250、42.5、4.2e3、±1.5 这几种写法。
_NUM = r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
#
# 英文文献里百分比绝大多数写成 "99.5 percent" 而不是 "99.5%"，只认 `%` 会漏掉
# 大量数值（实测一篇摘要里 relative density 99.5 percent、porosity 0.5 percent
# 都抽不到）。percent / per cent / pct / percentage 都收，输出统一归一成 `%`。
_UNIT_PATTERN = (
    r"(?:percent|per\s*cent|percentage|pct"
    r"|%|MPa|GPa|HV|HRC|HB|HBW|μm|um|µm|nm|mm/s|m/s|g/cm3|kg/m3"
    r"|A/cm2|μA/cm2|uA/cm2|mV|kW|W|mm|cm|°C|℃|K|Hz|s)"
)
_VALUE_RE = re.compile(rf"({_NUM})\s*({_UNIT_PATTERN})?", re.IGNORECASE)

# 单位别名 → 规范写法。比对与展示都用规范写法，避免「99.5 percent」和「99.5 %」
# 被当成两个不同的值。
_UNIT_ALIASES: dict[str, str] = {
    "percent": "%",
    "percentage": "%",
    "pct": "%",
    "per cent": "%",
    "per cent.": "%",
}

# 相对变化量的标志词。数值紧跟着这些词时，它是「高/低了多少」而不是指标的绝对值。
# 实测踩到：原文 "extensive porosity ... translated to ~30% lower fatigue strength"，
# 30% 是疲劳强度的降幅，被错标成了「孔隙率 30%」。
_RELATIVE_CHANGE_WORDS = (
    "lower",
    "higher",
    "greater",
    "less",
    "increase",
    "decrease",
    "reduce",
    "reduction",
    "improvement",
    "improve",
    "higher than",
    "lower than",
)

# 找到指标名后，从这个位置往后 / 往前多远之内找数值
_WINDOW_AFTER = 120
_WINDOW_BEFORE = 40

# 互补指标：两者之和恒为 100%，共享同一批数值。
#
# 实测踩到的错配（准确率校验与「实验对比」页都复现过）：
# 原文 "... relative density above 99.5 percent. Lack-of-fusion porosity
# dominates at energy density below 45 J/mm3 ..."。
# 抽「孔隙率」时，porosity 之后只有 45/90 J/mm3（单位不是 %），
# 于是 _find_value 回退到指标名之前，抓到 99.5 percent，
# 把「相对密度 99.5%」记成了「孔隙率 99.5%」。
# 对比表里于是出现「我的孔隙率 0.8% vs 文献 99.5%，delta=-98.7」这种荒谬结果。
#
# 判定依据不是「窗口里出现过互补词」，而是「谁离这个数值更近」——
# 因为同一段里两个指标常常同时出现（"relative density of 99.7 percent
# and porosity of 0.3 percent"），只看共现会把正确的匹配也误杀。
_COMPLEMENTARY_METRICS: dict[str, tuple[str, ...]] = {
    "孔隙率": ("relative density", "相对密度", "致密度", "致密化程度"),
    "相对密度": ("porosity", "孔隙率", "气孔率"),
}


@dataclass
class ExtractedMetric:
    """从文献里抽出的一个可比数值。"""

    metric: str  # 规范指标名，例："抗拉强度"
    matched_term: str  # 原文里命中的词，例："tensile strength"
    value: float
    unit: str
    chunk_id: str
    chunk_index: int
    quote: str  # 原文片段，供前端展示与人工核对

    def as_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "matched_term": self.matched_term,
            "value": self.value,
            "unit": self.unit,
            "chunk_id": self.chunk_id,
            "chunk_index": self.chunk_index,
            "quote": self.quote,
        }


@dataclass
class ExtractedSections:
    """从分块拼出的三段内容。缺的部分是空字符串，不是占位文字。"""

    title: str = ""
    abstract: str = ""
    abstract_zh: str = ""
    keywords: list[str] = field(default_factory=list)
    methods: str = ""  # 方法/工艺相关句子
    results: str = ""  # 结果相关句子
    conclusion: str = ""  # 结论相关句子
    chunk_count: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "abstract": self.abstract,
            "abstract_zh": self.abstract_zh,
            "keywords": self.keywords,
            "methods": self.methods,
            "results": self.results,
            "conclusion": self.conclusion,
            "chunk_count": self.chunk_count,
        }


# ---------- 句级切分 ----------
# 中英文混排：中文按 。！？ 切，英文按 . ! ? 切（要求后面跟空格或结尾，避免切开 3.5）
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？])|(?<=[.!?])\s+")

_METHOD_HINTS = (
    "method",
    "experiment",
    "specimen",
    "sample",
    "process parameter",
    "fabricat",
    "制备",
    "实验",
    "试样",
    "方法",
    "工艺",
)
_RESULT_HINTS = (
    "result",
    "showed",
    "increased",
    "decreased",
    "improved",
    "compared with",
    "结果",
    "表明",
    "提高",
    "降低",
    "优于",
)
_CONCLUSION_HINTS = (
    "conclusion",
    "in summary",
    "we conclude",
    "this review",
    "future direction",
    "结论",
    "综上",
    "本文",
    "展望",
)


def _split_sentences(text: str) -> list[str]:
    parts = [seg.strip() for seg in _SENTENCE_SPLIT_RE.split(text or "") if seg and seg.strip()]
    return parts


def _pick_sentences(chunks: list[str], hints: tuple[str, ...], limit: int = 3) -> str:
    """从全部分块里挑出命中关键词的句子，最多 limit 句。

    不分章节地全文扫：演示库的分块是 800 字等分切片，章节标题可能落在任意一块里，
    按 chunk_index 假设章节目录会错位。
    """
    picked: list[str] = []
    seen: set[str] = set()
    for chunk in chunks:
        for sentence in _split_sentences(chunk):
            low = sentence.lower()
            if not any(h in low for h in hints):
                continue
            key = sentence[:60]
            if key in seen:
                continue
            seen.add(key)
            picked.append(sentence)
            if len(picked) >= limit:
                return " ".join(picked)
    return " ".join(picked)


# ---------- 对外的三个能力 ----------


def build_sections(chunks: list[dict[str, Any]]) -> ExtractedSections:
    """把一篇文献的全部分块拼成结构化三段。

    Args:
        chunks: 按 chunk_index 升序的分块，每项至少含 `id` / `chunk_index` / `text`

    Returns:
        `ExtractedSections`。抽不到的字段是空字符串，调用方据此显示空态。
    """
    if not chunks:
        return ExtractedSections()

    texts = [str(c.get("text") or "") for c in chunks]
    joined = "\n".join(texts)

    result = ExtractedSections(chunk_count=len(chunks))

    # 标题：第一块的第一个非空行。分块 0 的固定格式是「标题\n\n作者：…」
    first_lines = [ln.strip() for ln in texts[0].splitlines() if ln.strip()]
    if first_lines:
        result.title = first_lines[0][:500]

    # 摘要：定位「摘要：」到「关键词：」之间
    m = re.search(r"摘\s*要[:：]\s*(.+?)(?=关键词[:：]|【中文|$)", joined, re.DOTALL)
    if m:
        result.abstract = re.sub(r"\s+", " ", m.group(1)).strip()[:4000]

    # 中文摘要：定位「【中文…」之后的段落
    m = re.search(r"【中文[^】]*】\s*(.+?)(?=关键词[:：]|$)", joined, re.DOTALL)
    if m:
        result.abstract_zh = re.sub(r"\s+", " ", m.group(1)).strip()[:4000]

    # 关键词：支持 、 和 , 两种分隔
    m = re.search(r"关键词[:：]\s*(.+)", joined)
    if m:
        raw = m.group(1).strip()
        parts = re.split(r"[、,，;；]\s*", raw)
        result.keywords = [p.strip() for p in parts if p.strip()][:20]

    result.methods = _pick_sentences(texts, _METHOD_HINTS)
    result.results = _pick_sentences(texts, _RESULT_HINTS)
    result.conclusion = _pick_sentences(texts, _CONCLUSION_HINTS)

    return result


def extract_metrics(chunks: list[dict[str, Any]]) -> list[ExtractedMetric]:
    """从分块里抽「指标 + 数值 + 单位」。

    策略：先按词表找指标词出现的位置，再在该位置附近找数值。
    反过来（先找所有数字再判断属于哪个指标）会把「2023 年」「第 3 部分」这类噪声全收进来。

    Returns:
        去重后的指标列表。**抽不到就返回空列表**，不编造。
    """
    found: list[ExtractedMetric] = []
    seen: set[tuple[str, float, str]] = set()

    for chunk in chunks:
        text = str(chunk.get("text") or "")
        if not text:
            continue
        low = text.lower()
        chunk_id = str(chunk.get("id") or "")
        chunk_index = int(chunk.get("chunk_index") or 0)

        for metric_name, unit_candidates, synonyms in _METRIC_LEXICON:
            # 每个指标在每块里只取第一个命中，避免同一块反复记同一条
            hit_pos = -1
            hit_term = ""
            for term in synonyms:
                pos = low.find(term.lower())
                if pos >= 0 and (hit_pos < 0 or pos < hit_pos):
                    hit_pos = pos
                    hit_term = term
            if hit_pos < 0:
                continue

            window_start = max(0, hit_pos - _WINDOW_BEFORE)
            window_end = min(len(text), hit_pos + len(hit_term) + _WINDOW_AFTER)
            window = text[window_start:window_end]

            value_match = _find_value(
                window,
                unit_candidates,
                # 指标名在窗口内的结束位置：优先在它**之后**找数值。
                # 不传的话 "1043 ± 18 MPa and yield strength of 951" 会先抓到
                # 抗拉强度的 1043，屈服强度就被错标成 1043（准确率校验里的实测错误）。
                after_pos=hit_pos + len(hit_term) - window_start,
                # 互补指标不许回退：分块边界常常正好切在指标词中间
                # （实测 "…relative den|sity above 99.5 percent"），
                # 此时前缀里找不到互补词，靠字符串回溯判不出来，只能直接放弃。
                allow_before=metric_name not in _COMPLEMENTARY_METRICS,
            )
            if value_match is None:
                continue

            value, unit, value_pos = value_match

            # 兜底校验：值若更靠近互补指标，丢弃（宁可空也不给错数）
            competitor = _complementary_owner(
                low, window_start, hit_pos, hit_term, value_pos, metric_name
            )
            if competitor is not None:
                logger.info(
                    "剔除以互补指标名义错配的值 metric=%s value=%s%s 归属=%s",
                    metric_name, value, unit, competitor,
                )
                continue

            key = (metric_name, value, unit)
            if key in seen:
                continue
            seen.add(key)

            found.append(
                ExtractedMetric(
                    metric=metric_name,
                    matched_term=hit_term,
                    value=value,
                    unit=unit,
                    chunk_id=chunk_id,
                    chunk_index=chunk_index,
                    quote=window.strip()[:300],
                )
            )

    return found


def _find_value(
    window: str,
    unit_candidates: tuple[str, ...],
    *,
    after_pos: int = 0,
    allow_before: bool = True,
) -> tuple[float, str, int] | None:
    """在窗口内找第一个「数值(+单位)」，返回 (数值, 单位, 数值在 window 内的起始位置)。

    Args:
        window: 指标名周围的文本片段
        unit_candidates: 该指标可能的单位
        after_pos: 指标名在 window 内的结束位置。**优先只在这一位置之后找值**，
            找不到才回退到整个窗口。用来避免「屈服强度」抓到前面「抗拉强度」的数值。
        allow_before: 是否允许回退到指标名之前找值。互补指标（孔隙率 ↔ 相对密度）
            必须传 False，原因见 _COMPLEMENTARY_METRICS 的注释。

    有单位候选时优先返回单位匹配的；没有单位候选（如 F1）则接受任意数值。

    两个实测踩到的坑，在这里统一处理：

    1. **± 后面的误差值不是指标值。**
       原文 "tensile strength of 1043 ± 18 MPa"，1043 才是强度，18 是测量误差。
       原实现会抓到 18（因为 18 紧跟单位），准确率校验里这类错误占 2/9。
       做法：若匹配到的数字前面紧邻 ±／+/-／± ，跳过它并把前一个数字当作值。

    2. **数字被截断。**
       原文 "hardness from 321 to 75xx"，正则从更长的数字中间截出一段。
       做法：检查数字前后是否紧贴字母（非单词边界），是则跳过。
    """
    matches = list(_VALUE_RE.finditer(window))
    if not matches:
        return None

    # 先在指标名之后找；找不到再放开到整个窗口（有些文献把值写在指标名之前，
    # 例如表格里 "385 MPa 的抗拉强度"）
    regions = (after_pos, 0) if allow_before else (after_pos,)
    for region_start in regions:
        picked = _pick_from_matches(window, matches, unit_candidates, region_start)
        if picked is not None:
            return picked
    return None


def _pick_from_matches(
    window: str,
    matches: list[re.Match[str]],
    unit_candidates: tuple[str, ...],
    region_start: int,
) -> tuple[float, str, int] | None:
    """在 region_start 之后的所有匹配里挑第一个合用的值。

    返回 (数值, 展示单位, 数值在 window 内的起始位置)——位置用于后续判断
    这个值是不是被别的指标「抢」过去的（见 _owned_by_complementary_metric）。
    """
    candidates: list[tuple[float, str, int]] = []

    for idx, m in enumerate(matches):
        if m.start() < region_start:
            continue

        raw_num, raw_unit = m.group(1), (m.group(2) or "")
        try:
            num = float(raw_num)
        except ValueError:
            continue

        # 坑 2：数字被从更长的串里截断（如 75xx 里的 48）
        before = window[m.start() - 1] if m.start() > 0 else ""
        after_pos_num = m.end(1)
        after = window[after_pos_num] if after_pos_num < len(window) else ""
        if before.isalpha() or after.isalpha():
            continue

        # 坑 1：这是 ± 后面的误差值，跳过；真正的指标值是前一个数字
        prefix = window[max(0, m.start() - 4) : m.start()]
        if "±" in prefix or "+/-" in prefix:
            if candidates:
                continue
            if idx > 0:
                try:
                    num = float(matches[idx - 1].group(1))
                except ValueError:
                    continue
            else:
                continue

        unit = raw_unit.strip()

        # 坑 3：相对变化量不是绝对值。
        # "~30% lower fatigue strength" 里的 30% 是降幅，不是孔隙率。
        tail = window[after_pos_num : after_pos_num + 18].lower()
        if any(w in tail for w in _RELATIVE_CHANGE_WORDS):
            continue

        if not unit_candidates:
            candidates.append((num, unit, m.start()))
            continue

        # 单位规范化后比对（μm 和 um 视为同一个）
        norm = _norm_unit(unit)
        if norm and norm in {_norm_unit(u) for u in unit_candidates}:
            # 展示时把 percent/pct 归一成 %，其余单位保持原文写法
            display = _UNIT_ALIASES.get(unit.lower().rstrip("."), unit)
            candidates.append((num, display, m.start()))

    return candidates[0] if candidates else None


def _complementary_owner(
    low: str,
    window_start: int,
    hit_pos: int,
    hit_term: str,
    value_pos: int,
    metric_name: str,
) -> str | None:
    """判断某个数值是否其实属于它的互补指标。

    Args:
        low: 整段文本的小写形式（用于跨窗口边界查找）
        window_start: 窗口在整段文本里的起点
        hit_pos: 当前指标词在整段文本里的起点
        hit_term: 命中的指标词原文
        value_pos: 数值在**窗口内**的起点
        metric_name: 当前正在抽取的指标名

    Returns:
        若该值更应归属互补指标，返回那个互斥词；否则返回 None。

    规则：在数值之前（最多回看一个窗口）找出「最近的指标词」。
    若最近的是互补词而不是当前指标词，判为错配。

    为什么要比「距离」而不是「是否出现」：
    原文里两个指标常常同时出现
    （"relative density of 99.7 percent and porosity of 0.3 percent"），
    只看共现会把正确匹配也误杀。而按距离判定，99.7 归 relative density、
    0.3 归 porosity，两边都对。
    """
    competitors = _COMPLEMENTARY_METRICS.get(metric_name)
    if not competitors:
        return None

    value_abs = window_start + value_pos

    # 在数值之前回看一个窗口（+30 容差），找出「离这个数值最近的指标词」是谁。
    # 不限定只看当前指标词之后——实测的错配恰恰是
    # porosity 在数值**之后**，靠回退抓到了它前面 relative density 的值。
    lookback = max(0, value_abs - _WINDOW_BEFORE - 30)
    prefix = low[lookback:value_abs]
    if not prefix:
        return None

    # 当前指标词在数值前最后一次出现的位置
    cur_pos = prefix.rfind(hit_term.lower())
    cur_end = cur_pos + len(hit_term) if cur_pos >= 0 else -1

    # 互补词在数值前最后一次出现的位置
    best_word: str | None = None
    best_end = -1
    for comp in competitors:
        pos = prefix.rfind(comp)
        if pos >= 0:
            end = pos + len(comp)
            if end > best_end:
                best_end = end
                best_word = comp

    if best_word is None:
        return None

    # 互补词比当前指标词更靠近这个数值 → 这个值是互补指标的
    if best_end > cur_end:
        return best_word
    return None


def _norm_unit(unit: str) -> str:
    """单位规范化：比对与展示都用规范写法。"""
    u = (
        unit.strip()
        .replace("µ", "μ")
        .replace("u", "μ")
        .lower()
    )
    # percent / pct / percentage 统一成 %
    u = _UNIT_ALIASES.get(u, _UNIT_ALIASES.get(u.rstrip("."), u))
    return u


def compare_with_record(
    record_metrics_key: dict[str, Any],
    literature: list[ExtractedMetric],
) -> list[dict[str, Any]]:
    """把「我的实验值」和「文献里抽到的值」按指标名对齐，供对比表渲染。

    Args:
        record_metrics_key: 实验记录的 `metrics_key`，形如 {"抗拉强度": 420, "延伸率": 12.5}
        literature: `extract_metrics` 的结果

    Returns:
        每项 {"metric", "mine", "literature": [...], "delta", "delta_pct"}。
        该指标在文献里没有对应值时 `literature` 为空列表，`delta` 为 None——
        **不填 0**，0 会被误读成"文献值就是 0"。
    """
    grouped: dict[str, list[ExtractedMetric]] = {}
    for item in literature:
        grouped.setdefault(item.metric, []).append(item)

    rows: list[dict[str, Any]] = []
    metrics = set(record_metrics_key) | set(grouped)
    for metric in sorted(metrics):
        mine_raw = record_metrics_key.get(metric)
        mine: float | None = None
        if isinstance(mine_raw, (int, float)) and not isinstance(mine_raw, bool):
            mine = float(mine_raw)

        lit = grouped.get(metric, [])
        lit_values = [x.value for x in lit]
        best = max(lit_values) if lit_values else None

        delta: float | None = None
        delta_pct: float | None = None
        if mine is not None and best is not None:
            delta = mine - best
            if best != 0:
                delta_pct = delta / abs(best) * 100

        rows.append(
            {
                "metric": metric,
                "mine": mine,
                "literature": [x.as_dict() for x in lit],
                "literature_best": best,
                "delta": delta,
                "delta_pct": delta_pct,
            }
        )
    return rows


# ---------- 模型辅助抽取（可选路径） ----------
_LLM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "has_comparable_data": {
            "type": "boolean",
            "description": "材料里是否存在可直接比较的定量数值",
        },
        "metrics": {
            "type": "array",
            "description": "抽出的数值，没有就返回空数组",
            "items": {
                "type": "object",
                "properties": {
                    "metric": {"type": "string", "description": "规范指标名，如 抗拉强度"},
                    "value": {"type": "number", "description": "数值，不带单位"},
                    "unit": {"type": "string", "description": "单位，如 MPa"},
                    "quote": {"type": "string", "description": "原文中包含该数值的句子"},
                },
                "required": ["metric", "value", "unit", "quote"],
            },
        },
        "note": {
            "type": "string",
            "description": "若 has_comparable_data 为 false，说明为什么（例：仅定性描述）",
        },
    },
    "required": ["has_comparable_data", "metrics"],
}


def extract_with_llm(chunks: list[dict[str, Any]]) -> dict[str, Any]:
    """用大模型判断并抽取可比数值（规则抽不到时的兜底）。

    只在调用方明确需要时用：慢、花钱、有随机性。
    模型不可用会抛 `LLMJsonError`，调用方应捕获并降级到规则结果，而不是让接口 500。
    """
    texts = [str(c.get("text") or "") for c in chunks if c.get("text")]
    if not texts:
        return {"has_comparable_data": False, "metrics": [], "note": "该文献没有分块内容"}

    data, model = extract_structured(
        instruction=(
            "从下面的文献内容中抽取可直接用于横向比较的定量指标数值。"
            "只抽明确写出的数值，不要换算、不要推测、不要从年份或引用编号里取数。"
            "如果内容里只有定性描述（如「显著提高」「明显改善」），"
            "把 has_comparable_data 设为 false，metrics 返回空数组，并在 note 里说明原因。"
        ),
        payload={"文献内容": "\n".join(texts)[:12000]},
        schema=_LLM_SCHEMA,
    )
    data["model"] = model
    return data


def new_id() -> uuid.UUID:
    """供测试与上层构造 id 用，保证与模型默认值同一实现。"""
    return uuid.uuid4()
