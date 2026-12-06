"""保存的检索（B3-6）。

## 它解决什么

文献库里「金融 + 星标 + 未分类」这类组合是**反复要回到的视图**，
而每次都要重新点四五个控件。侧栏里给它一个名字，点一下就回去。

## 为什么叫「智能分类」而不是「保存的检索」

它是侧栏里与「研究方向」「只看」并列的一组筛选入口。
叫「保存的检索」，用户会以为是一份搜索历史（只读、越积越多）；
叫「智能分类」，语义是「我定义的一个视图」（可增可删、每天在用）。
前端文案用后者，代码与接口仍用 `saved_search` —— 两者不是同一个东西：
接口名要稳定，展示名要对用户友好。

## 存的是什么

`query_json` 里只有**可复现的最小筛选集**（见迁移 `0029` 的 docstring）：
`q` / `tag` / `starred` / `year` / `project_id` / `sort` / `order`。
**不存 `page` / `page_size`**，也不存任何瞬时 UI 状态。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    String,
    Uuid,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class SavedSearch(Base):
    """一条保存的检索条件。"""

    __tablename__ = "saved_searches"
    __table_args__ = (
        Index("ix_saved_searches_owner", "owner_id", "created_at"),
        # 同一个人不能有两个同名分类：侧栏里长得一样，点哪个都不确定
        Index("uq_saved_searches_owner_name", "owner_id", "name", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)

    #: 筛选条件（可复现的最小集）。PG 用 jsonb（可索引），SQLite 用 TEXT
    query_json: Mapped[dict] = mapped_column(
        JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False, default=dict
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<SavedSearch {self.name!r} owner={self.owner_id}>"
