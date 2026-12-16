"""趋势雷达（P7，2026-12-16）的响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class TrendDirection(BaseModel):
    """一个方向（学科）在窗口内逐年的文献数。"""

    subject: str
    #: 窗口内该方向合计
    total: int
    #: 逐年计数：{"2022": 5, ..., "2026": 16}（键为字符串，缺的年份补 0）
    by_year: dict[str, int] = Field(default_factory=dict)
    #: 该方向窗口内文献最多的年份（全为 0 时 None）
    peak_year: int | None = None
    peak_count: int = 0


class TrendHotTerm(BaseModel):
    """一个热词逐年的文献数 + 升降温判定。"""

    term: str
    #: 窗口内出现该词的文献数（去重后）
    total: int
    by_year: dict[str, int] = Field(default_factory=dict)
    #: 窗口前半段合计 / 后半段合计（5 年窗口：前 2 年 vs 后 2 年，中间那年不参与比较）
    early: int
    recent: int
    #: recent - early
    delta: int
    #: up / down / flat
    trend: str


class TrendRadar(BaseModel):
    """趋势雷达：方向折线 + 热词迁移。"""

    #: 窗口年份（升序），如 [2022, 2023, 2024, 2025, 2026]
    years: list[int]
    directions: list[TrendDirection]
    #: 窗口内文献合计（= 各方向 total 之和 + 无学科的那部分）
    window_total: int
    total_visible: int
    #: 年份为空 → 单列，不混入任何一年
    no_year: int
    #: 年份早于窗口 → 单列
    older: int
    #: 没有学科名的文献（不计入任何方向）
    no_subject: int
    hot_terms: list[TrendHotTerm]
    #: 热词的入榜门槛（至少出现在几篇文献标题里）
    min_term_docs: int
    #: 口径说明（前端原样显示）
    note: str
