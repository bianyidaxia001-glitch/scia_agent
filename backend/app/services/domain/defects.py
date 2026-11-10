"""FR5.2 缺陷本体识别与自动标注（球化、孔隙、裂纹、飞溅、未熔合等）。

关键设计：
- **本体匹配**：只标注本体内的缺陷类型（受控词表），结果可复核；
- **否定过滤**：`未见裂纹`、`无孔隙`、`避免了球化` 等**否定语境不计为「存在缺陷」**，
  而是在证据句中标注 `negated=True`，避免把「做到了无缺陷」误判成「存在缺陷」——
  这是缺陷识别里最常见的假阳性来源；
- **排除「率」类表述**：`孔隙率`、`球化率` 属于性能指标（由 `properties` 处理），不算一次缺陷出现；
- **证据可溯**：每条标注保存段落/分块锚点（char 区间）与整句，供人工复核与前端定位。
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Any

from app.services.domain import ontology
from app.services.domain.extraction import split_sentences

logger = logging.getLogger(__name__)

# 句子级「无缺陷」表述（只放明确表示不存在的措辞；「抑制/消除」等由局部窗口判定，
# 否则会把「裂纹被抑制，但球化加剧」里的球化也误判成否定）
_ASSERTIVE_ABSENCE = ("无缺陷", "缺陷较少")
# 否定判定只看缺陷词**之前的一小段窗口**：句子级判定会把「未见裂纹，但出现球化」里的球化也误判为否定
_NEGATION_WINDOW = 16
# 长窗口仅用于强缺失表述（英文并列列举时第二个缺陷词离 absence 会更远）
_CLAUSE_WINDOW = 64

_CLAUSE_BOUNDARIES = ("，", ",", "、", "；", ";", "。", "！", "？", "!", "?", "\n")
_PROPERTY_SUFFIXES = ("率", "度")


def _clause_before(sentence: str, position: int) -> str:
    """取缺陷词所在小句内、缺陷词之前的部分（在最近的分句符号处截断）。"""
    left = sentence[:position]
    cut = 0
    for index, char in enumerate(left):
        if char in _CLAUSE_BOUNDARIES:
            cut = index + 1
    return left[cut:]


@dataclass(slots=True)
class DefectHit:
    """一条缺陷标注。"""

    canonical: str
    raw_term: str
    category: str
    negated: bool
    confidence: float
    char_start: int
    char_end: int
    sentence: str
    sentence_start: int
    evidence_kind: str  # observed（报告存在） / suppressed（报告被抑制/消除）

    def as_dict(self) -> dict[str, Any]:
        """转为可序列化结构。"""
        return asdict(self)


def _is_negated(sentence: str, position_in_sentence: int) -> bool:
    """判断缺陷词是否处于否定语境（限定在**同一小句**内判断）。

    - 先在最近的分句符号（，、；。等）处截断，取小句内缺陷词之前的部分，
      因此「未见裂纹，但扫描速度过高会加剧球化」里的球化**不会**被判为否定；
    - 短窗口（16 字）覆盖中文「未见裂纹」「避免了球化」与英文 "without cracking"；
    - 长窗口（64 字）只匹配强缺失表述，用于英文并列列举
      "the absence of cracking and balling defects" 这类第二个缺陷词离否定词较远的情况。
    """
    clause = _clause_before(sentence, position_in_sentence)
    if not clause:
        return False
    near = clause[max(0, len(clause) - _NEGATION_WINDOW) :].lower()
    if any(cue in near for cue in ontology.NEGATION_CUES):
        return True
    far = clause[max(0, len(clause) - _CLAUSE_WINDOW) :].lower()
    return any(cue in far for cue in ontology.CLAUSE_ABSENCE_CUES)


def _is_metric_mention(text: str, end: int) -> bool:
    """`孔隙率` 这类以「率/度」结尾的表述属于性能指标，不计为缺陷出现。"""
    tail = text[end : end + 1]
    return tail in _PROPERTY_SUFFIXES


def find_defects(text: str) -> list[DefectHit]:
    """识别文本中的缺陷提及（含否定标记与证据句）。"""
    if not text:
        return []

    hits: list[DefectHit] = []
    consumed: list[tuple[int, int]] = []

    for alias in ontology.DEFECT_PATTERNS:
        spec = ontology.DEFECT_INDEX[alias]
        assert isinstance(spec, ontology.DefectSpec)
        pattern = ontology.alias_regex((alias,))
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(not (end <= s or start >= e) for s, e in consumed):
                continue
            if _is_metric_mention(text, end):
                continue
            consumed.append((start, end))

            sentence_start = 0
            sentence = text[:200]
            for item_start, item_end, item_text in split_sentences(text):
                if item_start <= start < item_end:
                    sentence_start, sentence = item_start, item_text
                    break

            negated = _is_negated(sentence, start - sentence_start)
            suppressed = any(cue in sentence for cue in _ASSERTIVE_ABSENCE)
            evidence_kind = "suppressed" if (negated or suppressed) else "observed"
            confidence = 0.55 if evidence_kind == "suppressed" else 0.9

            hits.append(
                DefectHit(
                    canonical=spec.canonical,
                    raw_term=match.group(0),
                    category=spec.category,
                    negated=negated,
                    confidence=confidence,
                    char_start=start,
                    char_end=end,
                    sentence=sentence.strip(),
                    sentence_start=sentence_start,
                    evidence_kind=evidence_kind,
                )
            )

    hits.sort(key=lambda item: (item.char_start, item.canonical))
    return hits


def defect_metrics(
    gold: set[str],
    predicted: set[str],
) -> dict[str, float]:
    """缺陷识别准确率（FR5.2 验收口径：准确率 ≥85%，人工复核）。

    以「文档级缺陷类型集合」比对：准确率 = 交集 / 预测集合大小（即精确率口径，
    与需求「识别准确率」的常规理解一致），同时给出召回率与 F1 以便复核。
    """
    true_positive = len(gold & predicted)
    precision = 0.0 if not predicted else true_positive / len(predicted)
    recall = 0.0 if not gold else true_positive / len(gold)
    f1 = 0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall)
    return {
        "accuracy": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "gold_total": len(gold),
        "pred_total": len(predicted),
        "true_positive": true_positive,
    }


def summarize_defects(hits: list[DefectHit]) -> dict[str, Any]:
    """汇总统计：按缺陷类型计数（区分「报告存在」与「报告被抑制」）。"""
    observed: dict[str, int] = {}
    suppressed: dict[str, int] = {}
    for hit in hits:
        bucket = suppressed if hit.evidence_kind == "suppressed" else observed
        bucket[hit.canonical] = bucket.get(hit.canonical, 0) + 1
    return {
        "total": len(hits),
        "observed": observed,
        "suppressed": suppressed,
        "categories": sorted({hit.category for hit in hits}),
    }


def highlight(text: str, hits: list[DefectHit]) -> str:
    """在原文中把缺陷词标记出来（供人工复核时快速定位）。"""
    if not hits:
        return text
    pieces: list[str] = []
    cursor = 0
    for hit in sorted(hits, key=lambda item: item.char_start):
        if hit.char_start < cursor:
            continue
        pieces.append(text[cursor : hit.char_start])
        marker = f"[[{hit.canonical}]]" if hit.evidence_kind == "observed" else f"[[~{hit.canonical}]]"
        pieces.append(marker)
        cursor = hit.char_end
    pieces.append(text[cursor:])
    return "".join(pieces)


__all__ = [
    "DefectHit",
    "defect_metrics",
    "find_defects",
    "highlight",
    "summarize_defects",
]
