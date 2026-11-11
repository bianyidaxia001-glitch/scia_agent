"""FR5.1 工艺参数抽取（激光功率、波长、脉宽、频率、扫描速度、粉末材料、层厚、气氛等）。

方法：**受控本体 + 规则抽取**，不做「任意识别」，因此结果可解释、可复核，且不会凭空生成参数。
- 术语识别：按本体别名最长匹配（`本体/ontology.py`），已消费的字符区间不再重复匹配；
- 数值解析：支持单值、区间（`200—400`、`200-400`、`200~400`、`200 至 400`、`200 to 400`）、
  比较限定（`≥`/`≤`/`约`/`不低于`/`不高于`/`以下`/`以上`）；
- **单位必须与本参数匹配**：单位不在本参数的换算表中即判为「邻居参数/性能的值」，直接丢弃——
  这是参数抽取里最常见的错配来源（例如把「致密度 99.5%」当成扫描速度的值）；
- **距离与句子约束**：值与术语的字符距离超过阈值、或跨越句末标点，一律丢弃；
- 单位归一化：按 `ParameterSpec.conversions` 换算到标准单位（`kW→W`、`m/s→mm/s`、`mm→μm`）；
- 置信度：规范名 + 数值 + 单位 0.9；无数值 0.45；数值越界再打五折并标记 `outlier` 要求人工复核；
- 字符锚点：记录 `char_start/char_end` 与整句，保证可回溯原文（与 RAG 分块锚点一致）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from typing import Any

from app.services.domain import ontology

logger = logging.getLogger(__name__)

# 数值、区间分隔、限定词、单位
_NUM = r"(\d+(?:\.\d+)?)"
_RANGE_SEP = r"\s*(?:[—–\-~～]|至|到|to)\s*"
_UNIT_ALIASES: tuple[str, ...] = (
    "mm/s", "m/s", "cm/s", "μm/s", "um/s",
    "J/mm^3", "J/mm3", "J·mm-3", "J/mm³",
    "kW", "W", "MHz", "kHz", "Hz",
    "ms", "μs", "µs", "us", "ns", "ps", "fs",
    "μm", "µm", "um", "nm", "mm",
    "ppm", "%", "℃", "°C", "MPa", "GPa", "HV", "HRC",
)
_UNIT_ALT = "|".join(re.escape(item) for item in sorted(_UNIT_ALIASES, key=len, reverse=True))
# 单位后不得紧跟字母数字（避免把 "W" 当成 "Wear" 的开头、把 "mm" 当成 "mm2" 的开头）
_UNIT_RE = rf"(?P<unit>{_UNIT_ALT})(?![A-Za-z0-9])"
_QUALIFIER = (
    r"(?P<qual>≥|<=|≤|>=|>|<|约|大约|不低于|不高于|不小于|不大于|最大|最小|最高|最低)?"
)
_VALUE_WITH_UNIT = re.compile(
    rf"{_QUALIFIER}\s*{_NUM}\s*(?:{_RANGE_SEP})?\s*(?P<num2>\d+(?:\.\d+)?)?\s*{_UNIT_RE}",
    re.IGNORECASE,
)

# 「数值 + per 短语」写法：英文论文里体能量密度、扫描速度等常写成
# `55 J per cubic millimetre`、`1200 mm per second`，其中分母是**词**而非符号，
# 上面的 _VALUE_WITH_UNIT 接不住（它只认 `/mm3` 这类符号写法）。
#
# 这里专门把「分子单位 + per/divided by + 分词」归一成符号单位（J/mm3、mm/s），
# 否则 `1200 mm per second` 会被 _VALUE_WITH_UNIT 解析成单位 `mm`，分母被静默丢掉——
# 那是错的（mm ≠ mm/s），但错误不报错，最危险，所以必须优先匹配。
_PER_DENOMINATOR: dict[str, str] = {
    "cubic millimetre": "/mm3",
    "cubic millimeter": "/mm3",
    "cubic millimetres": "/mm3",
    "cubic millimeters": "/mm3",
    "mm3": "/mm3",
    "mm^3": "/mm3",
    "mm³": "/mm3",
    "second": "/s",
    "seconds": "/s",
    "sec": "/s",
    "s": "/s",
    "minute": "/min",
    "minutes": "/min",
    "min": "/min",
}
_DENOM_ALT = "|".join(
    re.escape(item) for item in sorted(_PER_DENOMINATOR, key=len, reverse=True)
)
# 分子单位到符号的归一（只收会出现在 per 结构里的那些）
_PER_NUMERATOR: dict[str, str] = {
    "j": "J",
    "w": "W",
    "kw": "kW",
    "mm": "mm",
    "m": "m",
    "cm": "cm",
    "hz": "Hz",
    "khz": "kHz",
    "mhz": "MHz",
}
_PER_NUM_ALT = "|".join(
    re.escape(item) for item in sorted(_PER_NUMERATOR, key=len, reverse=True)
)
_VALUE_WITH_PER = re.compile(
    rf"{_QUALIFIER}\s*{_NUM}\s*(?:{_RANGE_SEP})?\s*(?P<num2>\d+(?:\.\d+)?)?\s*"
    rf"(?P<numer>{_PER_NUM_ALT})(?![A-Za-z0-9])"
    # 只认 `per` / `divided by` 这类**词**连接，不认 `/` 符号。
    # 符号写法（`800 mm/s`）本来就是 _VALUE_WITH_UNIT 的强项，如果这里也认，
    # 同一个窗口里 per 规则会抢先抓到更远的 `800 mm/s`，把最近的 `250 W` 挤掉。
    rf"\s+(?:per|divided\s+by)\s+"
    rf"(?P<denom>{_DENOM_ALT})(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_RANGE_RE = re.compile(rf"{_NUM}{_RANGE_SEP}{_NUM}", re.IGNORECASE)
_QUALIFIED_SINGLE_RE = re.compile(
    rf"(?P<qual>≥|<=|≤|>=|>|<|约|大约|不低于|不高于|不小于|不大于)\s*{_NUM}"
)
# 值之后的补充限定（中文常见：500 ppm 以下）
_TRAILING_QUALIFIER_RE = re.compile(r"^\s*(以下|以内|不超过|之上|以上|以下均)")
_UPPER_LIMIT_TRAILING = ("以下", "以内", "不超过")

# 文本型参数的受控取值
SCAN_STRATEGY_TERMS: tuple[str, ...] = (
    "条纹扫描", "棋盘扫描", "螺旋扫描", "正交扫描", "往复扫描", "轮廓扫描",
    "层间旋转", "旋转 67", "旋转67", "旋转 90", "旋转90", "stripe", "chessboard", "meander",
)

_WINDOW_AFTER = 48
_WINDOW_BEFORE = 28
# 值与术语之间允许的最大字符距离（单位已校验时放宽，无单位时收紧）
_GAP_WITH_UNIT = 24
_GAP_WITHOUT_UNIT = 12
_GAP_BEFORE_WITH_UNIT = 22
_GAP_BEFORE_WITHOUT_UNIT = 8


@dataclass(slots=True)
class ParameterHit:
    """一条参数抽取结果。"""

    canonical: str
    raw_term: str
    raw_text: str
    unit: str
    value_min: float | None
    value_max: float | None
    is_range: bool
    qualifier: str | None
    text_value: str | None
    confidence: float
    outlier: bool
    char_start: int
    char_end: int
    sentence: str
    sentence_start: int

    def as_dict(self) -> dict[str, Any]:
        """转为可序列化结构。"""
        return asdict(self)


@dataclass(slots=True)
class PropertyHit:
    """一条性能指标抽取结果（FR5.4 推荐的目标量依据）。"""

    canonical: str
    raw_term: str
    unit: str
    value: float | None
    value_max: float | None
    direction: str
    confidence: float
    char_start: int
    char_end: int
    sentence: str
    sentence_start: int

    def as_dict(self) -> dict[str, Any]:
        """转为可序列化结构。"""
        return asdict(self)


@dataclass(slots=True)
class TermHit:
    """材料 / 工艺等无值术语的命中。"""

    kind: str
    canonical: str
    raw_term: str
    char_start: int
    char_end: int
    sentence: str
    sentence_start: int

    def as_dict(self) -> dict[str, Any]:
        """转为可序列化结构。"""
        return asdict(self)


def split_sentences(text: str) -> list[tuple[int, int, str]]:
    """按中文/英文句末标点切句，返回 (start, end, sentence)。"""
    result: list[tuple[int, int, str]] = []
    start = 0
    for index, char in enumerate(text):
        if char in "。；！？!?;\n":
            segment = text[start : index + 1]
            if segment.strip():
                result.append((start, index + 1, segment))
            start = index + 1
    tail = text[start:]
    if tail.strip():
        result.append((start, len(text), tail))
    return result


def _sentence_span(text: str, position: int) -> tuple[int, int, str]:
    for start, end, sentence in split_sentences(text):
        if start <= position < end:
            return start, end, sentence
    return 0, len(text), text[:200]


def _normalize_unit(unit: str) -> str:
    """单位归一化的键：小写并把各种微米/微秒符号统一。"""
    return unit.strip().lower().replace("µ", "μ")


def _unit_supported(spec: ontology.ParameterSpec, unit: str | None) -> bool:
    if unit is None:
        return False
    return _normalize_unit(unit) in {_normalize_unit(key) for key in spec.conversions}


def _unit_matches_property(spec: ontology.PropertySpec, unit: str | None) -> bool:
    """性能单位匹配（允许 μ/µ 与大小写差异；无单位的性能允许省略）。"""
    if unit is None:
        return False
    return _normalize_unit(unit) == _normalize_unit(spec.unit)


def _parse_value(text: str) -> dict[str, Any] | None:
    """在给定片段中解析「值 + 单位（+ 区间）」，返回窗口内偏移以便精确定位原文。

    匹配顺序有意义：**先试 per 短语**，再试常规单位。
    否则 `1200 mm per second` 会被常规单位解析成 `unit='mm'`（分母被静默丢弃），
    不报错但语义是错的——这类「错得很安静」的情况比解析失败更难排查。
    """
    per_match = _VALUE_WITH_PER.search(text)
    if per_match is not None:
        first = float(per_match.group(2))
        second = float(per_match.group("num2")) if per_match.group("num2") else None
        numerator = _PER_NUMERATOR[per_match.group("numer").lower()]
        denominator = _PER_DENOMINATOR[per_match.group("denom").lower()]
        # `/s` 这类分母和分子合并成 mm/s；`/mm3` 合并成 J/mm3
        unit = f"{numerator}{denominator}"
        return {
            "value_min": first,
            "value_max": second,
            "unit": unit,
            "qualifier": per_match.group("qual"),
            "is_range": second is not None and second > first,
            "matched": per_match.group(0).strip(),
            "match_start": per_match.start(),
            "matched_end": per_match.end(),
        }

    match = _VALUE_WITH_UNIT.search(text)
    if match is not None:
        first = float(match.group(2))
        second = float(match.group("num2")) if match.group("num2") else None
        trailing = _TRAILING_QUALIFIER_RE.match(text[match.end() :])
        qualifier = match.group("qual")
        if trailing is not None and trailing.group(1) in _UPPER_LIMIT_TRAILING:
            qualifier = qualifier or "≤"
        return {
            "value_min": first,
            "value_max": second,
            "unit": match.group("unit"),
            "qualifier": qualifier,
            "is_range": second is not None and second > first,
            "matched": match.group(0).strip(),
            "match_start": match.start(),
            "matched_end": match.end(),
        }

    range_match = _RANGE_RE.search(text)
    if range_match is not None and float(range_match.group(2)) > float(range_match.group(1)):
        return {
            "value_min": float(range_match.group(1)),
            "value_max": float(range_match.group(2)),
            "unit": None,
            "qualifier": None,
            "is_range": True,
            "matched": range_match.group(0).strip(),
            "match_start": range_match.start(),
            "matched_end": range_match.end(),
        }

    qualified = _QUALIFIED_SINGLE_RE.search(text)
    if qualified is not None:
        return {
            "value_min": float(qualified.group(2)),
            "value_max": None,
            "unit": None,
            "qualifier": qualified.group("qual"),
            "is_range": False,
            "matched": qualified.group(0).strip(),
            "match_start": qualified.start(),
            "matched_end": qualified.end(),
        }

    return None


def _apply_qualifier(
    qualifier: str | None, low: float, high: float | None
) -> tuple[float, float | None]:
    """把「≥ / ≤ / 约」等限定转成区间语义。"""
    if qualifier is None:
        return low, high
    if qualifier in {"≥", ">=", "不低于", "不小于", "最小", "最低"}:
        return low, None
    if qualifier in {"≤", "<=", "<", "不高于", "不大于", "最大", "最高"}:
        return low, low if high is None else high
    return low, high


def _candidate_value(
    *,
    windows: list[tuple[str, int, str]],
    sentence_start: int,
    sentence_end: int,
    alias_start: int,
    alias_end: int,
    claimed: list[tuple[int, int]],
    unit_supported,
) -> tuple[dict[str, Any], int, int] | None:
    """在候选窗口中挑出合法的「值」：单位匹配 + 距离约束 + 不跨句 + 未被占用。"""
    for window, base, kind in windows:
        parsed = _parse_value(window)
        if parsed is None:
            continue
        unit = parsed["unit"]
        if unit is not None and not unit_supported(unit):
            continue
        value_start = base + parsed["match_start"]
        value_end = base + parsed["matched_end"]
        gap = value_start - alias_end if kind == "after" else alias_start - value_end
        limit = (
            _GAP_WITH_UNIT if kind == "after" else _GAP_BEFORE_WITH_UNIT
        ) if unit is not None else (
            _GAP_WITHOUT_UNIT if kind == "after" else _GAP_BEFORE_WITHOUT_UNIT
        )
        if gap < 0 or gap > limit:
            continue
        if value_start < sentence_start or value_end > sentence_end:
            continue
        if any(not (value_end <= s or value_start >= e) for s, e in claimed):
            continue
        return parsed, value_start, value_end
    return None


def _text_value(spec: ontology.ParameterSpec, window: str) -> str | None:
    """文本型参数取值（气氛 / 材料 / 扫描策略）。"""
    lowered = window.lower()
    if spec.canonical == "气氛":
        for alias, canonical in sorted(ontology.ATMOSPHERE_INDEX.items(), key=lambda kv: -len(kv[0])):
            if alias in lowered:
                return canonical
        return None
    if spec.canonical == "粉末材料":
        for alias in ontology.MATERIAL_PATTERNS:
            if alias in lowered:
                return ontology.MATERIAL_INDEX[alias].canonical  # type: ignore[union-attr]
        return None
    if spec.canonical == "扫描策略":
        for term in SCAN_STRATEGY_TERMS:
            if term.lower() in lowered:
                return term
        return None
    return None


def extract_parameters(text: str) -> list[ParameterHit]:
    """从正文抽取工艺参数（返回按位置排序的结果）。"""
    if not text:
        return []

    hits: list[ParameterHit] = []
    consumed: list[tuple[int, int]] = []
    claimed_values: list[tuple[int, int]] = []

    for alias in ontology.PARAMETER_PATTERNS:
        spec = ontology.PARAMETER_INDEX[alias]
        assert isinstance(spec, ontology.ParameterSpec)
        for match in ontology.alias_regex((alias,)).finditer(text):
            start, end = match.span()
            if any(not (end <= s or start >= e) for s, e in consumed):
                continue
            consumed.append((start, end))

            sentence_start, sentence_end, sentence = _sentence_span(text, start)
            before_start = max(0, start - _WINDOW_BEFORE)
            after = text[end : end + _WINDOW_AFTER]
            before = text[before_start:start]

            if not spec.numeric:
                # 窗口**不含命中别名自身**：否则「粉末材料」会被自己的别名「材料」当作取值
                window = before + after
                text_value = _text_value(spec, window)
                hits.append(
                    ParameterHit(
                        canonical=spec.canonical,
                        raw_term=match.group(0),
                        raw_text=match.group(0),
                        unit="",
                        value_min=None,
                        value_max=None,
                        is_range=False,
                        qualifier=None,
                        text_value=text_value,
                        confidence=0.85 if text_value else 0.4,
                        outlier=False,
                        char_start=start,
                        char_end=end,
                        sentence=sentence.strip(),
                        sentence_start=sentence_start,
                    )
                )
                continue

            candidate = _candidate_value(
                windows=[(after, end, "after"), (before, before_start, "before")],
                sentence_start=sentence_start,
                sentence_end=sentence_end,
                alias_start=start,
                alias_end=end,
                claimed=claimed_values,
                # B023 误报：lambda 在本次调用内被同步消费，不会逃逸到下一轮迭代
                unit_supported=lambda unit: _unit_supported(spec, unit),  # noqa: B023
            )
            if candidate is None:
                hits.append(
                    ParameterHit(
                        canonical=spec.canonical,
                        raw_term=match.group(0),
                        raw_text=match.group(0),
                        unit="",
                        value_min=None,
                        value_max=None,
                        is_range=False,
                        qualifier=None,
                        text_value=None,
                        confidence=0.45,
                        outlier=False,
                        char_start=start,
                        char_end=end,
                        sentence=sentence.strip(),
                        sentence_start=sentence_start,
                    )
                )
                continue

            parsed, value_start, value_end = candidate
            claimed_values.append((value_start, value_end))
            unit = parsed["unit"]
            value_min, unit_name = _normalize_value(spec, parsed["value_min"], unit)
            value_max = None
            if parsed["value_max"] is not None:
                value_max = _normalize_value(spec, parsed["value_max"], unit)[0]
            value_min, value_max = _apply_qualifier(parsed["qualifier"], value_min, value_max)

            confidence = 0.9 if unit is not None else 0.6
            outlier = False
            if spec.value_range is not None:
                low, high = spec.value_range
                check_high = value_max if value_max is not None else value_min
                if value_min < low or check_high > high:
                    outlier = True
                    confidence = round(confidence * 0.5, 4)

            # 值可能在术语之前（「1064 nm 波长」），原文区间需按两者并集
            raw_start = min(start, value_start)
            raw_end = max(end, value_end)
            hits.append(
                ParameterHit(
                    canonical=spec.canonical,
                    raw_term=match.group(0),
                    raw_text=text[raw_start:raw_end].strip(),
                    unit=unit_name,
                    value_min=value_min,
                    value_max=value_max,
                    is_range=bool(parsed["is_range"]),
                    qualifier=parsed["qualifier"],
                    text_value=None,
                    confidence=confidence,
                    outlier=outlier,
                    char_start=raw_start,
                    char_end=raw_end,
                    sentence=sentence.strip(),
                    sentence_start=sentence_start,
                )
            )

    return _dedupe(hits)


def _dedupe(hits: list[Any]) -> list[Any]:
    """同一 (术语, 句) 内只保留一条：有值的优先，否则保留最先出现的一条。

    修订前会出现「同一句里既有『扫描速度 600-1200 mm/s』又有一条无值的『扫描速度』」，
    后者只是同一句话里的另一次别名命中（例如「扫描速度过高」），会造成计数虚高。
    """
    ordered = sorted(hits, key=lambda item: (item.char_start, item.canonical))

    def has_value(hit: Any) -> bool:
        numeric = getattr(hit, "value_min", None)
        if numeric is None:
            numeric = getattr(hit, "value", None)
        return numeric is not None or getattr(hit, "text_value", None) is not None

    best: dict[tuple[str, int], Any] = {}
    for hit in ordered:
        key = (hit.canonical, hit.sentence_start)
        current = best.get(key)
        if current is None or (has_value(hit) and not has_value(current)):
            best[key] = hit
    return sorted(best.values(), key=lambda item: (item.char_start, item.canonical))


def _normalize_value(spec: ontology.ParameterSpec, value: float, unit: str | None) -> tuple[float, str]:
    """按本体换算表把数值归一到标准单位。"""
    if unit:
        normalized = _normalize_unit(unit)
        for key, factor in spec.conversions.items():
            if _normalize_unit(key) == normalized:
                return round(value * factor, 6), spec.unit
    return round(value, 6), unit or ""


def _find_terms(
    text: str,
    patterns: list[str],
    index: dict[str, object],
    *,
    kind: str,
) -> list[TermHit]:
    """按最长别名优先匹配术语（材料 / 工艺）。"""
    hits: list[TermHit] = []
    consumed: list[tuple[int, int]] = []
    for alias in patterns:
        spec = index[alias]
        canonical = getattr(spec, "canonical", str(spec))
        for match in ontology.alias_regex((alias,)).finditer(text):
            start, end = match.span()
            if any(not (end <= s or start >= e) for s, e in consumed):
                continue
            consumed.append((start, end))
            sentence_start, _sentence_end, sentence = _sentence_span(text, start)
            hits.append(
                TermHit(
                    kind=kind,
                    canonical=canonical,
                    raw_term=match.group(0),
                    char_start=start,
                    char_end=end,
                    sentence=sentence.strip(),
                    sentence_start=sentence_start,
                )
            )
    hits.sort(key=lambda item: (item.char_start, item.canonical))
    return hits


def find_materials(text: str) -> list[TermHit]:
    """识别材料提及。"""
    return _find_terms(text, ontology.MATERIAL_PATTERNS, ontology.MATERIAL_INDEX, kind="material")


def find_processes(text: str) -> list[TermHit]:
    """识别成形/后处理工艺提及。"""
    return _find_terms(text, ontology.PROCESS_PATTERNS, ontology.PROCESS_INDEX, kind="process")


def extract_properties(text: str) -> list[PropertyHit]:
    """抽取性能指标及其报告值（如「致密度达到 99.5%」「抗拉强度为 1200 MPa」）。"""
    if not text:
        return []

    hits: list[PropertyHit] = []
    consumed: list[tuple[int, int]] = []
    claimed_values: list[tuple[int, int]] = []

    for alias in ontology.PROPERTY_PATTERNS:
        spec = ontology.PROPERTY_INDEX[alias]
        assert isinstance(spec, ontology.PropertySpec)
        for match in ontology.alias_regex((alias,)).finditer(text):
            start, end = match.span()
            if any(not (end <= s or start >= e) for s, e in consumed):
                continue
            consumed.append((start, end))

            sentence_start, sentence_end, sentence = _sentence_span(text, start)
            before_start = max(0, start - _WINDOW_BEFORE)
            candidate = _candidate_value(
                windows=[
                    (text[end : end + _WINDOW_AFTER], end, "after"),
                    (text[before_start:start], before_start, "before"),
                ],
                sentence_start=sentence_start,
                sentence_end=sentence_end,
                alias_start=start,
                alias_end=end,
                claimed=claimed_values,
                # B023 误报：同上，闭包只在当前迭代内使用
                unit_supported=lambda unit: _unit_matches_property(spec, unit),  # noqa: B023
            )
            if candidate is None:
                hits.append(
                    PropertyHit(
                        canonical=spec.canonical,
                        raw_term=match.group(0),
                        unit="",
                        value=None,
                        value_max=None,
                        direction=spec.direction,
                        confidence=0.45,
                        char_start=start,
                        char_end=end,
                        sentence=sentence.strip(),
                        sentence_start=sentence_start,
                    )
                )
                continue

            parsed, value_start, value_end = candidate
            claimed_values.append((value_start, value_end))
            value = float(parsed["value_min"])
            value_max = float(parsed["value_max"]) if parsed["value_max"] is not None else None
            raw_start = min(start, value_start)
            raw_end = max(end, value_end)
            hits.append(
                PropertyHit(
                    canonical=spec.canonical,
                    raw_term=match.group(0),
                    unit=parsed["unit"] or spec.unit,
                    value=round(value, 6),
                    value_max=None if value_max is None else round(value_max, 6),
                    direction=spec.direction,
                    confidence=0.9 if parsed["unit"] is not None else 0.6,
                    char_start=raw_start,
                    char_end=raw_end,
                    sentence=sentence.strip(),
                    sentence_start=sentence_start,
                )
            )

    return _dedupe(hits)


def extraction_metrics(
    gold: list[tuple[str, float | str | None]],
    predicted: list[tuple[str, float | str | None]],
    *,
    tolerance: float = 0.0,
) -> dict[str, float]:
    """计算抽取的精确率 / 召回率 / F1（FR5.1 验收口径，基线由双方确认）。

    匹配规则：`(规范名, 归一化值)` 完全一致；数值允许 `tolerance` 相对误差（默认 0，即精确匹配）。
    """

    def normalize(items: list[tuple[str, float | str | None]]) -> set[tuple[str, str]]:
        result: set[tuple[str, str]] = set()
        for name, value in items:
            if isinstance(value, (int, float)):
                result.add((name, f"num:{round(float(value), 2)}"))
            elif value is None:
                result.add((name, "none"))
            else:
                result.add((name, f"text:{value}"))
        return result

    gold_set = normalize(gold)
    pred_set = normalize(predicted)
    if tolerance > 0:
        expanded = set(pred_set)
        for name, value in list(gold_set):
            if not value.startswith("num:"):
                continue
            target = float(value[4:])
            if target == 0:
                continue
            for pred_name, pred_value in list(pred_set):
                if pred_name != name or not pred_value.startswith("num:"):
                    continue
                if abs(float(pred_value[4:]) - target) / abs(target) <= tolerance:
                    expanded.add((name, value))
                    expanded.discard((pred_name, pred_value))
                    break
        pred_set = expanded

    true_positive = len(gold_set & pred_set)
    precision = 0.0 if not pred_set else true_positive / len(pred_set)
    recall = 0.0 if not gold_set else true_positive / len(gold_set)
    f1 = 0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall)
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "gold_total": len(gold_set),
        "pred_total": len(pred_set),
        "true_positive": true_positive,
    }
