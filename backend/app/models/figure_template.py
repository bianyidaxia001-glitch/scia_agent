"""图样式模板（D2）。

## 为什么要有这张表

绘图页早就支持「自定义样式」了（12 个字段：标题字号 / 轴字号 / 配色 / 图例位置 /
数值标签 / 网格 / 柱宽 / 线宽 / 平滑 / 面积 / 画布比例），但存在 **localStorage**。

后果与 B-4 的摘录一样（见 `utils/notes.ts` 文件头）：换浏览器、清缓存、换电脑，
用户攒的「期刊 A 的样式」全没 —— 而它的产品承诺恰恰是
「**下次投同一本期刊时不用重新调一遍**」。这个承诺在 localStorage 上不成立。

## 为什么不复用 `library_figures` 的某一列

样式模板不是「一张图」，它没有 file_key、没有像素尺寸、不参与拼图。
塞进图库表意味着：列表查询要么多过滤一遍（`WHERE file_key IS NULL`），
要么让「我的图库」里出现一批点不开的条目。

## 为什么样式存 JSON 而不是 12 个列

12 个字段**总是一起读写**（套用是整套套用、保存是整套保存），
没有「只查标题字号」这种需求。12 个列会让迁移、schema、前端类型三处都要跟着改，
而它们的变化节奏完全一致 —— 那说明它们本来就是一份数据。

**代价要写清楚**：JSON 列没法用 SQL 约束保证「titleSize 在 8–48 之间」。
所以校验放在 `schemas/figure_template.py`（`FigureStylePayload` 的每个字段都带
`ge` / `le`），读出来时前端还会再过一次 `parseStyle()` 钳值。
两道都在，是因为**存进去的可能是老版本前端**（它不知道新加的范围）。

## 为什么 `name` 唯一约束是 (owner_id, name)

同一用户不能有两个「期刊 A」，否则下拉里两行一模一样、用户分不清自己在用哪个。
不同用户当然可以各有一个「期刊 A」—— 这是常见的（同门都在投同一本刊）。

重名时**覆盖而不是报错**：用户的真实意图是「更新我这套样式」，
弹一个 409 让他先删再存是多余的一步。这条判断与
`utils/figureStyle.upsertCustomStyle` 的 localStorage 版本一致 ——
行为不变，只是换了个存储位置。
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class FigureTemplate(Base):
    """一套命名的图样式。"""

    __tablename__ = "figure_templates"
    __table_args__ = (
        # 同一用户不能有两个同名模板（见模块说明）
        UniqueConstraint("owner_id", "name", name="uq_figure_templates_owner_name"),
        # 主查询：我的模板，按更新时间倒序（最近调的排前面）
        Index("ix_figure_templates_owner_updated", "owner_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False
    )

    #: 模板名（「期刊 A · 单栏」）。上限 40 与前端输入框一致
    name: Mapped[str] = mapped_column(String(40), nullable=False)

    #: 12 个样式字段。结构见 `schemas/figure_template.py::FigureStylePayload`。
    #:
    #: **不存「默认值以外的项」**，而是存全 12 项：缺字段要靠前端补默认值，
    #: 而默认值会随版本变 —— 那时老模板的观感会**静默改变**。存全量就没有这个问题。
    style: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    #: 重存 / 改名的时间。排序用它 —— 用户刚调过的那套应当排最前
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<FigureTemplate {self.name!r} owner={self.owner_id}>"
