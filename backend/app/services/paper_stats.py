"""写作统计（B5）：从版本历史聚合每日字数变化。

## 数据从哪来

`paper_section_versions` 是**保存前**的快照（见 `paper_version.snapshot` 的
docstring）。也就是说：某一版记录的是「这次保存之前那一版的内容」，
而"当前正文"是最后一个快照之后的状态。

想算「今天写了多少字」，可用的口径只有一种能对得上账：

```
今日增量 = 今天所有快照之后的最新状态 - 今天第一条快照之前的状态
```

也就是 `末次内容字数 - 首次快照字数`，**按章节分别算再求和**。

## 为什么不直接用「快照逐条做差再累加」

保存是「覆盖式」的：一次保存可能改一个字、也可能是整段重写。
逐条做差**会把删掉的字也算成正增长**（绝对值化之后），
或者算出负增量而用户只是删了自己不想要的一段。

而「今日首 vs 今日末」这个口径只回答一个问题：**净变化多少**。
净变化为负时如实显示负数 —— 删了 800 字也是今天的实际工作，
把它抹平会让统计看起来一直在涨，那种数字没人信。

## 为什么按章节分别算而不是算全篇总数

同一篇稿的不同章节各自有版本链。把全篇的字数直接相减，
会把「A 章删了 2000 字、B 章写了 2000 字」算成 0 —— 那是净变化没错，
但用户在同一天里换章重写的概率很高，那个 0 会让他以为统计坏了。

按章节分别算净变化再相加，结果仍是 0。**这两种算法在这种场景下等价**，
所以直接用「每章今日首 vs 今日末」更简单（少一次全篇扫描）。

## 连续天数怎么算

从今天往回数，直到某天没有净增长（含负增长）。用**日期集合**而不是
「今天 - 第一次写作日期」，因为中间完全没写的日子应该打断连续计数。
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.paper import PaperSection, PaperStatus
from app.models.paper_version import PaperSectionVersion
from app.services.rich_text import plain_chars

logger = logging.getLogger(__name__)

#: 统计窗口天数。90 天足够看出「这三个月有没有在写」，
#: 再长图上的点会挤成一团、而接口要多扫一堆历史行。
WINDOW_DAYS = 90


def _local_date(moment: datetime) -> date:
    """把带时区的时间转成本地日期。

    ## 为什么必须转时区

    `created_at` 存的是 UTC。直接 `.date()` 得到的是 UTC 日期，
    而用户在中国：晚上 8 点（UTC 12:00）写的字算「今天」没错，
    但**凌晨 1 点写的字会被算到前一天**。表现为「我明明今天半夜写了两千字，
    统计里却是 0」—— 那种错没人能想到是时区。

    用 `astimezone()` 让系统时区决定，而不是硬编码 +8：
    部署到别的时区时不需要改代码。
    """
    if moment.tzinfo is None:
        # SQLite 不存时区，读回来是 naive。按 UTC 解释 —— 写入时就是 UTC。
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone().date()


def build_stats(db: Session, *, draft_id: uuid.UUID) -> dict[str, Any]:
    """一篇稿的写作统计。

    **调用方必须已经校验过归属**（`get_owned_draft`）。这里只读数据。
    """
    sections = list(
        db.scalars(
            select(PaperSection)
            .where(PaperSection.draft_id == draft_id)
            .order_by(PaperSection.order_index.asc())
        ).all()
    )
    # 参考文献由引用池生成，不是作者写的。算进写作量会让「今天写了 3000 字」
    # 里混着 2000 字自动生成的条目 —— 那是虚报。
    body_sections = [s for s in sections if s.section_kind != "references"]
    section_by_id = {s.id: s for s in body_sections}

    versions = list(
        db.scalars(
            select(PaperSectionVersion)
            .where(PaperSectionVersion.section_id.in_(list(section_by_id)))
            .order_by(PaperSectionVersion.created_at.asc())
        ).all()
    )

    today = datetime.now(timezone.utc).astimezone().date()
    window_start = today - timedelta(days=WINDOW_DAYS - 1)

    #: 每天每章的「当日首快照字数」与「当日末状态字数」。
    #: `{date: {section_id: [first_snapshot_chars, last_known_chars]}}`
    daily: dict[date, dict[uuid.UUID, list[int]]] = {}

    for version in versions:
        day = _local_date(version.created_at)
        if day < window_start:
            continue
        chars = plain_chars(version.content)
        slot = daily.setdefault(day, {}).setdefault(version.section_id, [chars, chars])
        # 首快照只写一次；末状态每次更新（后一条快照代表更晚的内容）
        slot[1] = chars

    #: 今天之后的「当前状态」也要算进来 —— 最后一次保存之后用户可能又写了字
    #: （自动保存间隔 800ms，但统计请求可能落在那 800ms 里）。
    #: 只有当天已经有快照时才补，否则「今天第一次写但还没保存」会被算成 0，
    #: 而那正是用户最想看到 +N 的时刻。
    today_versions = [v for v in versions if _local_date(v.created_at) == today]
    if today_versions:
        for section in body_sections:
            if section.id not in daily.get(today, {}):
                continue
            daily[today][section.id][1] = plain_chars(section.content)

    daily_points: list[dict[str, Any]] = []
    for day in sorted(daily):
        total = 0
        for first_chars, last_chars in daily[day].values():
            total += last_chars - first_chars
        daily_points.append({"date": day.isoformat(), "delta": total})

    today_delta = 0
    for point in daily_points:
        if point["date"] == today.isoformat():
            today_delta = point["delta"]
            break

    #: 连续写作天数：从今天往回数，遇到「没有净增长」的天就停。
    #: **净增长为负也算写过**（删了 800 字是今天的工作），所以判据是
    #: 「这一天有版本记录」而不是「delta > 0」。
    active_days = {point["date"] for point in daily_points}
    streak = 0
    cursor = today
    while cursor.isoformat() in active_days:
        streak += 1
        cursor -= timedelta(days=1)

    total_chars = sum(plain_chars(s.content) for s in body_sections)

    return {
        "today_delta": today_delta,
        "streak_days": streak,
        "total_chars": total_chars,
        "daily": daily_points,
        "window_days": WINDOW_DAYS,
        "first_write_date": min(active_days) if active_days else None,
    }


def draft_status_is_active(status: str) -> bool:
    """草稿是否在「正在写」的状态。给统计卡片决定要不要提示「这篇已定稿」。"""
    return status not in {PaperStatus.archived.value, PaperStatus.submitted.value}
