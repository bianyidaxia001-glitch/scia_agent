"""开题报告组装（P3，2026-12-16）。

## 它是什么

选一个**选题方案**（`topic_plans`），可再挑一个**研究方案**（`ideas`）与一份**文献综述**
（`reviews`）→ 把已经存在的内容按开题报告 7 章的固定结构拼成一份 Word：

| # | 章 | 来源 | 没有来源时 |
|---|---|---|---|
| 1 | 研究背景 | 选题方案的 summary + 政策 / 市场 / 痛点三维 | 缺 → 写清「去 构思→选题 生成」 |
| 2 | 文献综述 | 综述的 `content.sections`（`[K]` 引用重编号为 `[n]`） | 缺 → 「去 写作→综述 生成一份」 |
| 3 | 研究问题 | 研究方案的 `problem` | 缺 → 「去 构思→方案 生成或选一个」 |
| 4 | 研究方法 | 研究方案的 `method` | 同上 |
| 5 | 创新点 | 研究方案的 `innovation` | 同上 |
| 6 | 进度安排 | 用户手填（`schedule_text`） | 缺 → 「按季度写里程碑」 |
| 7 | 参考文献 | 选题方案 evidence → 研究方案 related_docs → 综述 citations 去重 | 缺 → 一行提示 |

**不调大模型**：这是「组装」，不是「生成」—— 7 章里的文字都来自用户已有的材料或自己填的
进度；缺哪章就写「待补充」+ 去哪补。这是 P3 与 P1/P2 最大的不同：全同步、无 job、
200ms 内返回。

## 为什么 7 章固定、不能增删

开题报告的院校模板各不相同，但**七章是共同骨架**（也是 `ppt_templates.PROPOSAL` 的六个小节
+ 参考文献）。让用户增删章反而要配套一套编辑界面；导出后在 Word 里改标题即可。

## 为什么用独立表 `proposal_reports` 而不是每次现拼

- 同一组材料可以拼多次（换一份综述 / 换研究方案 / 补了进度）；
- 每次拼的结果要能回来再看（刷新还在）、能删；
- 表里存的是**快照**（章节文本 + 参考文献文本）：源材料改了，这份开题报告不跟着变
  —— 交出去的材料应当是可复现的。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow

#: 章节状态（唯一词汇表）
SECTION_OK = "ok"
SECTION_MISSING = "missing"


class ProposalReport(Base):
    """一份组装好的开题报告（快照）。"""

    __tablename__ = "proposal_reports"
    __table_args__ = (
        Index("ix_proposal_reports_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)

    #: 三个来源都是**快照 id + 标题**（不设 FK，源删了这份报告还留着）
    topic_plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    topic_plan_title: Mapped[str] = mapped_column(String(500), nullable=False)
    idea_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    idea_title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    review_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    review_title: Mapped[str | None] = mapped_column(String(500), nullable=True)

    #: 用户手填的「进度安排」原文（可为空 → 该章 missing）
    schedule_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: `[{key, heading, content, status, hint}]`（6 章；参考文献在 references 里）
    sections: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: `[{document_id, text}]` —— text 是 GB/T 7714 的条目（不含 `[n]` 前缀，渲染时加）
    references: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ProposalReport {self.id} {self.title!r}>"


def new_section(
    *, key: str, heading: str, content: str = "", status: str = SECTION_OK, hint: str = ""
) -> dict[str, Any]:
    return {"key": key, "heading": heading, "content": content, "status": status, "hint": hint}
