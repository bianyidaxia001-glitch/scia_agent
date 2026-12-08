"""候选期刊推荐（B5-33，2026-12-08）。

## 方法：用「相关论文发表在哪些刊」间接推

Crossref 没有「给定稿子，推荐期刊」的接口。硬造一个「匹配度」评分会是
黑箱 —— 用户看不出为什么推荐这本，也就不会信。

可行且**理由可解释**的做法：

1. 用标题 + 摘要去 Crossref 搜相关论文（`query.bibliographic`）；
2. 统计这批论文的 `container-title`（期刊名）分布；
3. 出现次数最多的那几本，就是「同类工作常发的地方」；
4. 理由直接写成「该刊有 N 篇主题相近的论文，例如《…》」。

这个理由用户能验证：点开举例的那篇，看是不是同一个方向。

## 必须写明「仅供参考」（D-19）

项目没有 Web of Science / Scopus 授权（风险登记 R1），所以：

- 数据来源只有 Crossref 的**开放元数据**，覆盖不全（很多中文刊、
  部分工程类期刊在 Crossref 上不登记）；
- 影响因子、分区、录用率**一概没有**；
- 界面文案只写「候选期刊」，**不写「建议投稿」** ——
  「建议」隐含了「这本更容易中」的判断，而这个方法给不出那个结论。

## 为什么不做缓存

Crossref 的查询延迟本来就只有几百毫秒，而「推荐期刊」是用户点一次看一次
的低频动作。加缓存要处理失效（新论文每天都在进 Crossref），
收益不抵复杂度。

## 失败时给什么

Crossref 不可达时**不返回假数据**，而是明确告知「查不到，请手动检索」。
给一份猜的列表比不给更糟：用户会当成真的去投。
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import get_settings
from app.core.errors import ApiError

logger = logging.getLogger(__name__)

#: 一次搜多少篇相关论文。20 够看出期刊分布，再多会让 Crossref 慢下来。
SEARCH_ROWS = 20

#: 最多给几个候选。
MAX_CANDIDATES = 5

#: 名称归一化时的最大长度（有些期刊名带副标题，太长不便展示）。
MAX_NAME_CHARS = 120

_USER_AGENT = "SCIA-Research-Agent/2.0 (journal-suggest; mailto:{mailto})"


@dataclass(slots=True)
class JournalCandidate:
    """一本候选期刊。"""

    name: str
    publisher: str | None = None
    #: 这批相关论文里有几篇发在这本刊上（就是「匹配理由」的量化部分）
    match_count: int = 0
    #: 给用户看的理由（一句一句，前端逐条显示）
    reasons: list[str] = field(default_factory=list)
    #: 举例的论文标题（最多 3 条），让用户能自己验证
    samples: list[str] = field(default_factory=list)


def _query_text(title: str, abstract: str | None, keywords: list[str] | None) -> str:
    """拼查询串。

    ## 为什么标题重复一次

    `query.bibliographic` 是「在题录里搜这些词」，它对标题和摘要的词
    权重相同。标题是稿件最凝练的部分，重复一次能把它抬高 ——
    不加的话，一篇摘要写得长的稿子会被摘要里的次要词带偏。

    摘要只取前 400 字：Crossref 的查询串太长会 400，
    而摘要的后半通常是结论与展望，区分度低于前半。
    """
    parts = [title.strip(), title.strip()]
    if abstract:
        parts.append(abstract.strip()[:400])
    if keywords:
        parts.extend(keywords[:5])
    return " ".join(part for part in parts if part)


def suggest(
    *,
    title: str,
    abstract: str | None = None,
    keywords: list[str] | None = None,
    client: httpx.Client | None = None,
) -> list[JournalCandidate]:
    """检索并汇总候选期刊。

    ## 抛什么

    `ApiError(400)` 输入为空；`ApiError(503)` Crossref 不可达。
    两者都不返回空列表 —— 空列表会被前端渲染成「没有候选期刊」，
    而那是「这篇稿子不适合任何期刊」的错误结论。
    """
    query = _query_text(title, abstract, keywords)
    if not query.strip():
        raise ApiError(400, "QUERY_EMPTY", "请先填写论文标题，再查候选期刊")

    settings = get_settings()
    url = f"{settings.CROSSREF_API_URL.rstrip('/')}/works"
    params: dict[str, Any] = {
        "query.bibliographic": query,
        "rows": SEARCH_ROWS,
        # 只要期刊论文：会议论文与数据集没有 container-title 意义
        "filter": "type:journal-article",
        "select": "title,container-title,publisher,issued,DOI",
    }
    if settings.CROSSREF_MAILTO:
        params["mailto"] = settings.CROSSREF_MAILTO

    headers = {
        "User-Agent": _USER_AGENT.format(mailto=settings.CROSSREF_MAILTO or "n/a"),
        "Accept": "application/json",
    }

    owns = client is None
    http = client or httpx.Client(timeout=settings.HTTP_TIMEOUT_SECONDS)
    try:
        response = http.get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise ApiError(
            503,
            "CROSSREF_UNAVAILABLE",
            f"查不到候选期刊：Crossref 不可达（{exc}）。"
            "可以稍后重试，或直接去期刊官网按关键词检索",
        ) from exc
    finally:
        if owns:
            http.close()

    if response.status_code >= 400:
        raise ApiError(
            503,
            "CROSSREF_UNAVAILABLE",
            f"Crossref 返回错误状态 {response.status_code}，请稍后重试",
        )

    try:
        items = response.json().get("message", {}).get("items", [])
    except (ValueError, AttributeError) as exc:
        raise ApiError(
            503, "CROSSREF_UNAVAILABLE", "Crossref 返回内容无法解析，请稍后重试"
        ) from exc

    return _rank(items)


def _rank(items: list[dict[str, Any]]) -> list[JournalCandidate]:
    """按「相关论文数」排期刊，取前 N。

    ## 为什么不用打分公式

    任何加权公式（期刊名相似度 × 0.3 + …）都需要调参，而参数没有依据。
    纯计数至少**可解释**：出现 8 次就是「有 8 篇相近的工作发在这里」。
    用户能自己核对，也能一眼看出「只有 1 篇」的候选不可靠。
    """
    counter: Counter[str] = Counter()
    publishers: dict[str, str | None] = {}
    samples: dict[str, list[str]] = {}

    for item in items:
        container = item.get("container-title") or []
        name = _clean_name(container[0] if isinstance(container, list) and container else None)
        if not name:
            continue

        counter[name] += 1
        if name not in publishers:
            publishers[name] = _first_str(item.get("publisher"))
        title = _clean_title(item.get("title"))
        if title and name not in samples:
            samples[name] = []
        if title and len(samples.get(name, [])) < 3:
            samples.setdefault(name, []).append(title)

    candidates: list[JournalCandidate] = []
    for name, count in counter.most_common(MAX_CANDIDATES):
        reasons = [
            f"这批相关论文里有 {count} 篇发在这本刊上",
        ]
        sample_list = samples.get(name, [])
        if sample_list:
            reasons.append(f"例如《{sample_list[0]}》")

        candidates.append(
            JournalCandidate(
                name=name[:MAX_NAME_CHARS],
                publisher=publishers.get(name),
                match_count=count,
                reasons=reasons,
                samples=sample_list,
            )
        )

    return candidates


def _clean_name(value: Any) -> str | None:
    """期刊名归一化。

    ## 做了什么

    - 去首尾空白、合并连续空格（Crossref 数据里常有 `"Additive　Manufacturing"` 全角空格）；
    - **不做大小写归一**：`Nature` 与 `NATURE` 在展示上应保留原样，
      而合并它们意义不大（真实数据里很少见）。

    空串返回 None（`container-title: [""]` 是见过的脏数据）。
    """
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _clean_title(value: Any) -> str | None:
    """论文标题取第一条并清洗。"""
    if isinstance(value, list) and value:
        return _clean_name(value[0])
    return None


def _first_str(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def disclaimer() -> str:
    """必须随候选一起返回的免责说明（D-19 / R1）。

    ## 为什么写这么长

    它要同时说清三件事：
      ① 数据来源（Crossref 开放元数据）与其覆盖局限；
      ② **没有**影响因子/分区/录用率（用户最想看的恰恰是这些）；
      ③ 这是「候选」不是「建议」—— 判断依据只有主题相近度。

    只说「仅供参考」四个字，用户不知道「参」的是什么。
    """
    # 纯文本，不带 markdown 星号：这段会直接渲染在界面上，
    # `**…**` 在不支持 markdown 的地方会原样显示成两个星号，
    # 看起来像编码错误。
    return (
        "候选期刊由 Crossref 开放元数据推断：统计与你主题相近的论文发表在哪些刊上，"
        "按相近论文数量排序。不包含影响因子、分区、录用率等任何投稿难度信息"
        "（本项目未获 Web of Science / Scopus 授权），也不代表这些刊更可能录用。"
        "Crossref 对中文期刊覆盖有限，请以期刊官网为准。"
    )
