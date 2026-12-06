"""多源结果合并与「0 条」诊断（B3-19 / B3-21，2026-12-04。

## 为什么合并放在服务层

`search_hits` 是**按源分行**存的（一次检索每个源一条 `SearchRun`，各自挂自己的命中）。
界面原来只展示 `runs[0]` 的命中，于是「4 个源都在跑，但用户只看到 1 个源的结果」——
另 3 个源的结果在库里、在接口里，就是不在屏幕上。

合并要做三件事，都需要能被单测钉住，所以不写在接口里：

1. **按去重键归并**（`dedup_key`，DOI 优先、退化为「标题+年份」的规范化串）；
2. **保留每源的原始名次**（`sources: [{source, rank}]`）——
   排序要用它，否则「Crossref 第 1 名」与「arXiv 第 40 名」拼在一起看不出谁更靠前；
3. **取最高分那条作为代表**：标题/摘要这些字段各源写法不同，
   高分那条通常字段更全（也是评分函数真正比较过的那条）。

## 「0 条」为什么必须单独诊断

原来的提示是「共 4 个源执行完成，全部成功」——指的是**没有源报错**。
但结果数是 0，用户看到「全部成功」只会更困惑：成功了为什么什么都没有？
这两个事实必须分开说，且给出**可执行**的下一步（去掉年份 / 改 OR / 换源）。
"""

from __future__ import annotations

from typing import Any, Iterable

#: 一次合并最多处理多少行。4 源 × 50 条 = 200，留足余量。
#: 超过说明这批数据不是「一次检索」该有的量（可能是历史遗留），截断比拖死页面好。
MAX_ROWS = 800


def merge_hits(rows: Iterable[Any]) -> list[dict[str, Any]]:
    """把同一批次的命中按去重键归并成一个列表。

    输入是 `SearchHit` 行（任意顺序），输出按 `relevance_score` 倒序。
    每项：
    - `id`：代表行（得分最高的那条）的 id —— 前端「导入」用它
    - `sources`：[{source, rank}]，`rank` 是该源内部的 1-based 名次
    - `source_count`：出现在几个源里（同一篇被 3 个源同时检到是「高置信」信号）

    **rank 必须先按源分组排完再合并**：直接按全局分数排，第 2 名会变成第 37 名，
    前端展示「该源第 2 条」时就会说错。
    """
    rows = list(rows)[:MAX_ROWS]
    if not rows:
        return []

    # 1) 先算每源内部名次（同一源内按分数倒序，同分按 id 稳定排序）
    per_run: dict[Any, list[Any]] = {}
    for row in rows:
        per_run.setdefault(row.run_id, []).append(row)
    rank_of: dict[Any, int] = {}
    for run_rows in per_run.values():
        ordered = sorted(
            run_rows, key=lambda r: (-(r.relevance_score or 0.0), str(r.id))
        )
        for index, row in enumerate(ordered, start=1):
            rank_of[row.id] = index

    # 2) 按去重键归并
    buckets: dict[str, list[Any]] = {}
    for row in rows:
        buckets.setdefault(row.dedup_key or f"id:{row.id}", []).append(row)

    merged: list[dict[str, Any]] = []
    for _key, group in buckets.items():
        # 代表行：分数最高（同分取 id 最小，保证多次请求结果稳定）
        best = sorted(
            group, key=lambda r: (-(r.relevance_score or 0.0), str(r.id))
        )[0]
        sources = sorted(
            (
                {"source": row.source, "rank": rank_of.get(row.id, 0)}
                for row in group
            ),
            key=lambda item: (item["rank"], item["source"]),
        )
        merged.append(
            {
                "id": best.id,
                "dedup_key": best.dedup_key,
                "title": best.title,
                "authors": list(best.authors or []),
                "year": best.year,
                "venue": best.venue,
                "doi": best.doi,
                "url": best.url,
                "abstract": best.abstract,
                "relevance_score": best.relevance_score,
                "score_reason": best.score_reason,
                "sources": sources,
                "source_count": len(group),
                "run_ids": [str(row.run_id) for row in group],
                # 「任一源判定已入库」就算已入库 —— 否则会出现
                # 「合并视图说未入库、单源视图说已入库」的自相矛盾
                "library_duplicate": any(row.library_duplicate for row in group),
                # state 取代表行的：代表行是最高分那条，它的 state 最接近用户会点的那条
                "state": best.state,
                "document_id": next(
                    (row.document_id for row in group if row.document_id), None
                ),
                "created_at": best.created_at,
            }
        )

    # 排序：源数多的优先（多源同现 = 更可信），再按分数
    merged.sort(key=lambda item: (-item["source_count"], -item["relevance_score"], str(item["id"])))
    return merged


def source_counts(rows: Iterable[Any]) -> dict[str, int]:
    """每源命中条数（合并前的原始计数），给「4 个源各 N 条」用。"""
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.source] = counts.get(row.source, 0) + 1
    return counts


def zero_hit_suggestions(
    *,
    total_hits: int,
    failed_sources: list[str],
    all_sources: list[str],
    year_from: int | None,
    year_to: int | None,
    keyword_count: int,
    boolean_logic: str,
    author_count: int,
    venue_count: int,
    relaxed: bool,
) -> tuple[bool, list[str]]:
    """返回 `(zero_hits, suggestions)`。

    ## 三种「零结果」要分开说

    | 情况 | 提示重点 |
    |---|---|
    | 所有源都失败 | 这是**故障**，不是「没找到」。先给失败原因，别让人去改查询 |
    | 部分源失败 + 0 条 | 既可能失败源本来有结果，也别放过查询本身的问题 |
    | 全部成功 + 0 条 | 这才是「真没找到」，给放宽建议 |

    原来把三种都写成「全部成功」，而它只描述「没有源报错」——
    用户读到的是「搜成功了但没东西」，无从判断是查询太窄还是源坏了。
    """
    if total_hits > 0:
        return False, []

    if all_sources and len(failed_sources) >= len(all_sources):
        return True, [
            f"这 {len(all_sources)} 个源全部报错，不是「没搜到」而是「没搜成」。"
            "先点「测试连接」看各源状态，或换一个源再试。",
        ]

    tips: list[str] = []

    if year_from or year_to:
        span = f"{year_from or '不限'}–{year_to or '不限'}"
        tips.append(f"去掉年份限制（当前 {span}）再试一次 —— 该方向的老文章往往才是主体")

    if boolean_logic.upper() == "AND" and keyword_count > 1:
        tips.append(
            f"把「全部命中」改成「命中任一」再试一次 —— 当前要求 {keyword_count} 个词同时出现"
        )

    if author_count or venue_count:
        parts = []
        if author_count:
            parts.append(f"{author_count} 个作者")
        if venue_count:
            parts.append(f"{venue_count} 个期刊")
        tips.append(f"放宽{'、'.join(parts)}限制 —— 作者/期刊筛选是最容易把结果筛空的一项")

    if failed_sources:
        tips.append(
            f"有 {len(failed_sources)} 个源报错（{'、'.join(failed_sources)}），"
            "它们本来可能有结果，先看失败原因"
        )

    # 中文方向几乎必然 4 个开放源都搜不到 —— 这条要说在前面，否则用户会以为系统坏了
    tips.append(
        "中文文献（知网/万方）只有登记、不采集，搜不到是正常的 —— 用 PDF / BibTeX 导入"
    )

    if relaxed:
        # 放宽后仍为 0：说明问题不在查询松紧，别再让用户调参了
        tips = [
            "已经按最宽松的条件搜过一遍仍然没有结果。换个说法（同义词、英文表述）"
            "或直接用 PDF / BibTeX 把这篇文献导进来更省时间。",
            *tips[-1:],
        ]

    return True, tips[:4]
