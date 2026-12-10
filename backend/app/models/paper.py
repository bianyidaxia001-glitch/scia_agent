"""论文草稿与章节模型（菜单 #9「论文撰写与修改」）。

## 为什么拆成 草稿 / 章节 两张表

论文是按章节写的，而「按章节生成」这个大模型调用必须以**单章**为粒度：
一次生成整篇的 token 量会超上下文，而且某一章不满意就得整篇重来。
拆表后每章可以独立生成、独立改写、独立记版本。

## 章节顺序为什么用整数而不是链表

`paper_sections.order_index` 用整数，拖拽排序时把中间节点重排即可。
链表（prev_id / next_id）看着优雅，但 SQLite 里做一次「拖到第 3 位」要更新三条记录的外键，
出错时容易断链，而且 ORM 里遍历要递归查询。整数排序在几十章的规模下代价可忽略。

## 为什么章节类型和标题分开存

`section_kind` 是枚举（摘要/引言/方法/结果/讨论/结论/参考文献），供「一键生成多章」按固定顺序遍历；
`title` 是用户可见的标题，可以改成「1. 引言」这种带编号的写法而不影响程序逻辑。
若只用 title，用户一改标题，程序的「找引言章节」就失效了。

## 版本

`revision` 单调递增，每次保存正文加一。改写功能（润色/缩写/扩写）落地时用它做撤销栈的锚点，
而不是另开一张历史表——5 天工期内，正文快照放一张表够用，放两张是过度设计。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db.session import Base
from app.models.user import utcnow


class PaperStatus(str, Enum):
    """论文草稿状态。"""

    drafting = "drafting"  # 撰写中
    review = "review"  # 内部审阅
    submitted = "submitted"  # 已投稿（与投稿台账呼应）
    archived = "archived"  # 归档


class SectionKind(str, Enum):
    """章节类型。

    固定这七类是为了「一键生成初稿」能按确定顺序遍历。
    自定义章节走 `other`，标题由用户自己起。
    """

    abstract = "abstract"  # 摘要
    introduction = "introduction"  # 引言
    methods = "methods"  # 方法
    results = "results"  # 结果
    discussion = "discussion"  # 讨论
    conclusion = "conclusion"  # 结论
    references = "references"  # 参考文献
    other = "other"  # 自定义章节


class PaperDraft(Base):
    """一篇论文草稿（元信息 + 全局设置）。"""

    __tablename__ = "paper_drafts"
    __table_args__ = (
        Index("ix_paper_drafts_owner_created", "owner_id", "created_at"),
        Index("ix_paper_drafts_owner_status", "owner_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    #: 所属研究方向（可空 = 未分类）。B2-9（2026-12-04）
    #:
    #: 与 `Document.project_id` 同一口径：**数据库层不建约束**（SQLite 加约束
    #: 需重建表，且默认不强制），删方向时由 `project_service.delete_project`
    #: 在应用层置空 —— 写在应用层才能被测试守住，换库行为也一致。
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("research_projects.id"), nullable=True
    )

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    # 关联的选题方案（可空：论文也可能来自别的来源）
    topic_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("topic_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=PaperStatus.drafting.value, index=True
    )

    # 目标期刊 / 会议，投稿台账会带过来
    target_venue: Mapped[str | None] = mapped_column(String(300), nullable=True)

    #: 版式模板 key（B4-9）。取值见 `services/paper_template.TEMPLATES`。
    #:
    #: 存 key 而不是整份参数：参数是**代码里的常量**（三个 dataclass），
    #: 存快照会让「改了模板参数之后老草稿不跟着变」—— 而那些参数本来就该
    #: 全站一致（它们是学术排版惯例，不是用户的个人偏好）。
    #:
    #: `server_default` 给 `journal_cn`：加这一列之前建的草稿也直接有一套
    #: 可用版式，不用回填脚本。
    template_key: Mapped[str] = mapped_column(
        String(32), nullable=False, default="journal_cn", server_default="journal_cn"
    )

    # 引用池：[{"document_id": "...", "cite_key": "Zhang2025", "formatted": "..."}]
    # 存快照而非只存 document_id：文献被删后引用格式仍可复现
    citation_pool: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )

    #: 目标总字数（B4，正文不含参考文献）。NULL = 未设定 —— 不显示进度条。
    #: 存成每篇的属性而不是用户偏好：会议短文 4000、期刊长文 12000，
    #: 共用一份目标会让第二篇的进度条一开始就是错的。
    target_words: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<PaperDraft {self.title!r} status={self.status}>"


class PaperSection(Base):
    """论文的一个章节。一条草稿下若干章节，按 order_index 升序排列。"""

    __tablename__ = "paper_sections"
    __table_args__ = (
        # 同一篇论文下，章节顺序不允许重复，否则渲染时顺序不确定
        UniqueConstraint("draft_id", "order_index", name="uq_paper_sections_draft_order"),
        Index("ix_paper_sections_draft_order", "draft_id", "order_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    draft_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("paper_drafts.id", ondelete="CASCADE"), nullable=False, index=True
    )

    section_kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SectionKind.other.value, index=True
    )
    # 用户可见标题，可带编号（"1. 引言"），不参与程序逻辑
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    content: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # 每次保存正文加一，供撤销与「改写前快照」使用
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    # 生成参数留痕：{"model": "...", "prompt_hint": "...", "generated_at": "..."}
    # 答辩被问「这段是模型生成的吗、怎么问的」时能答上来
    generation_meta: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    # 「这章写完了」（B3 大纲视图，迁移 0048）。
    # 只能由人标：内容写满却在改、和写完了不再动，在数据上完全一样，
    # 推导不出来。空/草稿才是自动判的（字数 0 与非 0）。
    is_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<PaperSection {self.title!r} order={self.order_index} rev={self.revision}>"
