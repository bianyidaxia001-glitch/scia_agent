"""组会一页纸（P6，2026-12-16）的响应模型。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class WeeklyReading(BaseModel):
    """读 / 记。"""

    #: 窗口内有笔记或标注的文献数（去重）—— 「读了几篇」
    documents: int
    notes: int
    annotations: int


class WeeklyGenerated(BaseModel):
    """窗口内新增的 7 类产出。键固定、缺省 0。"""

    reviews: int = 0
    topic_plans: int = 0
    ideas: int = 0
    paper_drafts: int = 0
    doc_matrices: int = 0
    defense_sets: int = 0
    proposal_reports: int = 0


class WeeklyExperiments(BaseModel):
    """窗口内有更新的实验（按状态拆分）。"""

    touched: int
    by_status: dict[str, int] = Field(default_factory=dict)


class WeeklySheet(BaseModel):
    """组会一页纸。`text` 是可直接复制的纯文本。"""

    days: int
    #: 展示用本地日期（MM-DD）
    since: str
    until: str
    reading: WeeklyReading
    #: 窗口内新入库的文献数
    documents_added: int
    generated: WeeklyGenerated
    experiments: WeeklyExperiments
    #: 窗口内什么都没有 → true（前端可给一句「这段时间没有记录」，不显示一串 0）
    empty: bool
    #: 可复制的纯文本
    text: str
    #: 口径说明（「读」按笔记/标注算）
    note: str

    model_config = {"extra": "ignore"}

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()
