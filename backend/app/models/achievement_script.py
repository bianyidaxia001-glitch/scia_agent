"""组会讲解稿版本（B5-25，2026-12-04）。

## 为什么要单独一张表

改造前讲解稿是**纯函数输出**：前端拿到 JSON 显示在弹窗里，关掉就没了；
用户点「换一版」→ 上一版直接消失。真实后果是：

- 中午调好的那版（重点讲了工艺窗口）下午想再念一遍，只能重新生成，
  而模型每次都给不同的稿子 —— **已经挑好的版本回不来了**；
- 想对比两版哪版更顺口，做不到；
- 换一版时如果新稿更差，没有退路。

所以每生成一次就落一行，生成 3 版 = 3 行并存，能选、能删。
这与 `reviews` 的「一次生成一条记录」是同一个口径。

## 为什么不存 status

综述有 `generating / completed / failed`，是因为它**先建行再干活**：
要在生成早期就把 id 交给 job（`on_created`），取消时才能定位到半成品。

讲解稿一次调用 10–30 秒、没有可分的阶段，**干完活才建行**。
没有「生成中」的行，也就不需要状态机 —— 表里每一行都是完整可读的稿子。
代价是取消时的清理窗口极小（见 `job_runner._discard_partial_result` 的
`achievement_script` 分支）：只有「稿子刚写完、job 还没收尾」那几毫秒。

## 为什么 highlights 存 JSON 而不是子表

它只是「这份稿子依次讲了哪几块」的字符串列表，没有独立生命周期
（不会单独查询、不会单独修改）。建子表只会多一次 join。

## `title` 为什么由后端生成

前端要显示「12-04 20:15 那一版」。让前端自己拼时间的话，
用户换个时区/换台机器看历史就错位了。生成时定格在 title 里，
同时也保留 `created_at` 供排序。
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class AchievementScript(Base):
    """一份已生成的组会讲解稿。"""

    __tablename__ = "achievement_scripts"
    __table_args__ = (
        # 主查询是「我的稿子按时间倒序」，两列一起走这条索引
        Index("ix_achievement_scripts_owner_created", "owner_id", "created_at"),
        Index("ix_achievement_scripts_project_id", "project_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    #: 所属课题（可空 = 未分类）。口径与 `Review.project_id` 一致：
    #: 数据库层不建约束，删课题时由 `project_service.delete_project` 置空。
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("research_projects.id"), nullable=True
    )

    #: 给用户看的一行标题：「组会讲解稿 · 5 项成果 · 12-04 20:15」
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")

    #: 生成时的入参快照 —— 用户要能看出「这版和那版差在哪」
    focus: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    only_include_in_ppt: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    script: Mapped[str] = mapped_column(Text, nullable=False, default="")
    opening: Mapped[str] = mapped_column(Text, nullable=False, default="")
    highlights: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)

    #: 统计口径与接口返回一致（非空白字符数 / 220 字每分钟）
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    covered_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)

    #: 这一版据哪些材料写的（A5，迁移 `0047`）。
    #:
    #: **存字符串快照而不是 id 外键**：讲解稿是那一刻的产物，依据也该固定在那天。
    #: 材料后来被删/改名，这里仍读得出当时的依据 —— 存 id 就只剩一串孤儿 uuid。
    #:
    #: `None` = 这一版生成于 A5 之前，那时候没有"用户勾选材料"这条路径，
    #: 也就没有来源可记。给 `[]` 会假装"当时确实有来源、只是没记"。
    sources: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<AchievementScript {self.title[:30]!r} {self.char_count}字>"
