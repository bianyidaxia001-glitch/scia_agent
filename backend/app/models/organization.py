"""机构（学校）模型。

## 为什么是一张表而不是 `users.school` 一个字符串

字符串会让「同一个学校」有两种写法（`内蒙古财经大学` / `内蒙财大`），
而机构是隔离的边界 —— 边界上有歧义，隔离就不可靠。
一张表 + 唯一约束 = 机构身份确定，`org_id` 引用它。

## 为什么只有 4 个字段

只放「隔离与展示」必需的东西。机构的属性会越加越多（域名、联系人、
合同到期时间、订阅套餐……），但每加一个都要有代码真的用它，
否则就是"设计了但没人用"的字段 —— 这个项目已经吃过这个亏。
真要做机构配置，等有第二个机构在用的时候再加。

## `is_default` 的语义

只表示「新用户没指定机构时落到这里」，**不参与任何权限判断**。
`org_scope.org_condition` 判的是「机构 id 相不相等」，不看这个标记。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class Organization(Base):
    """机构（学校 / 研究生院）。"""

    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    slug: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Organization {self.name} default={self.is_default}>"
