"""趋势雷达（P7，2026-12-16）——**纯查询，只读，不改库、不调模型、不做预测**。

## 给什么

1. **近 N 年 × 方向文献数**（N 默认 5）：`documents.subject` 的 6 个方向（金融 / 财政税收 /
   会计 / 审计 / 数字经济 / 统计学）逐年文献数 —— 折线/柱的直接数据源。
2. **热词迁移**：标题里的高频词逐年出现文献数（词 → 逐年计数 → 升温/降温）。

## 三条边界（写进 `NOTE`，随接口返回）

1. **不做预测**：只给已发生的年份计数，不外推、不给「明年会怎样」。
2. **年份为空 / 早于窗口的文献单列**：`no_year` / `older` 两个数单独给，不塞进任何一年
   （塞进去会让首年虚高，和 `graph_view.year_index` 对 `relations_without_year` 的处理同一理由）。
3. **热词 ≠ 研究热度**：中文没有分词库（不引新依赖），用 2–5 字 n-gram + 停用字过滤 +
   文档集去重；英文按词与相邻双词。它反映的是**标题措辞**，不是模型抽取的主题。

## 「方向」的口径

`documents.subject`（学科名，B9-12）—— 与「文献库 → 研究方向」同一套词。
统计只算**可见文献**（`library.visible_condition`，含软删除过滤），与其他统计口径一致。

## 热词的去重为什么需要

中文 n-gram 会把「全国统一大市场」切成「全国统」「国统一」「统一大市」…… 
同现于完全相同的一批文献时，只保留**最长**的那个（如 `全国统一` 与 `全国统一大` 文档集相同 → 留后者）；
英文同理（`listed` 与 `listed firms` 同文档集 → 留 `listed firms`）。
去重后每个词仍是原词恰好在若干篇标题里出现，不做任何拼写改写。

## 复杂度

只取可见文献的 `(id, title, year, subject)` 四列，全量在内存里数：337 篇 / 30 万字 → <50ms。
将来若涨到十万篇，这个实现要换成分批 + 抽样 —— 现在不做（不为没发生的规模提前优化）。
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.user import User
from app.services import library

#: 默认看几年（近 5 年）
DEFAULT_YEARS = 5
MIN_YEARS = 3
MAX_YEARS = 10

#: 热词最多返回多少个
DEFAULT_TOP_TERMS = 15
MAX_TOP_TERMS = 50

#: 一个热词至少在几篇文献的标题里出现（1 篇是偶发，2 篇仍偶然）
MIN_TERM_DOCS = 3

#: 中文停用字 / 词片段：n-gram 里含这些就不算词
CJK_STOP = (
    "的", "了", "与", "和", "及", "研究", "影响", "分析", "基于",
    "对", "在", "中", "于", "从", "到", "为", "以", "有关", "一个", "一种",
)

#: 英文停用词（标题里高频但无信息量的功能词）
EN_STOP = frozenset(
    "the and for with from that this into their its are was were has have had not but our "
    "we you they on of to in by an as at or is it be more less evidence study research effect "
    "effects impact how does do what when which who whom whose can could may might will would "
    "shall should about between among during after before under over than then them these "
    "those there here also such other some any each many most only own same very just because "
    "while where if so no nor too".split()
)

#: 固定说明（随接口返回；前端原样显示）
NOTE = (
    "「方向」= 文献的学科字段（documents.subject），按发表年份计数；"
    "年份为空、或早于窗口的文献单列，不混入任何一年。"
    "热词来自标题写法（中文按 2–5 字 n-gram 去停用字后去重，英文按词与相邻双词），"
    "它反映的是「标题措辞」不是「研究热度」。只给已发生的计数，不做预测。"
)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_LATIN_RE = re.compile(r"[A-Za-z][A-Za-z\-]+")


def _window_years(years: int, *, now: datetime | None = None) -> list[int]:
    """窗口年份（升序）：`[今年-years+1, ..., 今年]`。"""
    current = (now or datetime.now(timezone.utc)).astimezone().year
    return list(range(current - years + 1, current + 1))


def _title_terms(title: str) -> set[str]:
    """从一条标题里取候选词（集合，同一篇重复出现只算 1 次文档频次）。

    - 中文：按非汉字切段 → 每段取 2–5 字 n-gram，含停用字/词的丢掉；
    - 英文：小写词（≥3 字母、非停用词）+ 相邻两词组成的 bigram。
    """
    text = title or ""
    terms: set[str] = set()

    for segment in _CJK_RE.findall(text):
        length = len(segment)
        for size in range(2, 6):
            for start in range(0, length - size + 1):
                gram = segment[start : start + size]
                if any(stop in gram for stop in CJK_STOP):
                    continue
                terms.add(gram)

    words = [word.lower() for word in _LATIN_RE.findall(text)]
    words = [word for word in words if len(word) >= 3 and word not in EN_STOP]
    terms.update(words)
    for left, right in zip(words, words[1:]):
        terms.add(f"{left} {right}")
    return terms


def _dedupe_substrings(terms: list[str], docsets: dict[str, set[str]]) -> set[str]:
    """去掉「被更长词包含、且文档集完全相同」的短词（理由见模块 docstring）。

    只删「子串 + 同文档集」的：`corporate`(25 篇) 与 `corporate governance`(5 篇)
    文档集不同 → 两个都留（一个是词，一个是搭配）。
    """
    kept: set[str] = set()
    ordered = sorted(terms, key=lambda term: (-len(term), term))
    for term in ordered:
        if any(term in longer and docsets[term] == docsets[longer] for longer in kept):
            continue
        kept.add(term)
    return kept


def _trend_of(early: int, recent: int) -> str:
    if recent > early:
        return "up"
    if recent < early:
        return "down"
    return "flat"


def build_trends(
    db: Session,
    *,
    user: User,
    years: int = DEFAULT_YEARS,
    top_terms: int = DEFAULT_TOP_TERMS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """趋势雷达的全部数据（方向折线 + 热词迁移）。纯查询。"""
    window = _window_years(years, now=now)
    first_year, last_year = window[0], window[-1]
    half = max(1, len(window) // 2)

    rows = db.execute(
        select(Document.id, Document.title, Document.year, Document.subject).where(
            library.visible_condition(user)
        )
    ).all()

    directions: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    direction_total: dict[str, int] = defaultdict(int)
    #: 可见文献里出现过的**全部**学科（不限窗口）—— 窗口内为 0 的方向也要列出来，
    #: 否则「6 个方向」会变成「今年还剩几个方向」，用户看不出数字经济断档了
    all_subjects: set[str] = set()
    hot_docsets: dict[str, set[str]] = defaultdict(set)
    hot_year: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))

    total_visible = len(rows)
    no_year = 0
    older = 0
    in_window = 0
    no_subject = 0

    for doc_id, title, year, subject in rows:
        subject_text = (subject or "").strip()
        if subject_text:
            all_subjects.add(subject_text)
        else:
            no_subject += 1
        if year is None:
            no_year += 1
            continue
        if year < first_year or year > last_year:
            older += 1
            continue

        in_window += 1
        if subject_text:
            directions[subject_text][year] += 1
            direction_total[subject_text] += 1

        key = str(doc_id)
        for term in _title_terms(title or ""):
            hot_docsets[term].add(key)
            hot_year[term][year] += 1

    # ---------------- 方向（6 个） ----------------
    ordered_directions = sorted(
        all_subjects,
        key=lambda name: (-direction_total.get(name, 0), name),
    )
    direction_rows: list[dict[str, Any]] = []
    for name in ordered_directions:
        by_year = {str(year): directions[name].get(year, 0) for year in window}
        peak_year = max(window, key=lambda year: (directions[name].get(year, 0), year))
        peak_count = directions[name].get(peak_year, 0)
        direction_rows.append(
            {
                "subject": name,
                "total": direction_total.get(name, 0),
                "by_year": by_year,
                "peak_year": peak_year if peak_count > 0 else None,
                "peak_count": peak_count,
            }
        )

    # ---------------- 热词迁移 ----------------
    candidate_terms = [term for term, docs in hot_docsets.items() if len(docs) >= MIN_TERM_DOCS]
    kept_terms = _dedupe_substrings(candidate_terms, hot_docsets)

    hot_rows: list[dict[str, Any]] = []
    for term in kept_terms:
        by_year = {str(year): hot_year[term].get(year, 0) for year in window}
        early = sum(hot_year[term].get(year, 0) for year in window[:half])
        recent = sum(hot_year[term].get(year, 0) for year in window[-half:])
        hot_rows.append(
            {
                "term": term,
                "total": len(hot_docsets[term]),
                "by_year": by_year,
                "early": early,
                "recent": recent,
                "delta": recent - early,
                "trend": _trend_of(early, recent),
            }
        )
    hot_rows.sort(key=lambda item: (-item["total"], item["term"]))
    hot_rows = hot_rows[: max(1, top_terms)]

    return {
        "years": window,
        "directions": direction_rows,
        "window_total": in_window,
        "total_visible": total_visible,
        "no_year": no_year,
        "older": older,
        "no_subject": no_subject,
        "hot_terms": hot_rows,
        "min_term_docs": MIN_TERM_DOCS,
        "note": NOTE,
    }
