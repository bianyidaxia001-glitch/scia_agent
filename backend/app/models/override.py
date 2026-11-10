"""运行时配置覆盖（FR4.3 / FR4.4 的落地载体）。

为什么需要它：迭代若只写「日志」而不改变系统行为，就是空转。本表让**被采纳的迭代结果
真正生效且可回滚**——例如 A/B 采纳后写入 `idea.weights`，评分服务优先读取该覆盖值，
回滚时恢复上一值（无上一值时删除即可退回环境变量默认）。

只允许白名单键，避免变成任意配置注入口。
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, JSON, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow

# 允许被运行时覆盖的键（白名单 + 值校验说明）
ALLOWED_OVERRIDE_KEYS: dict[str, str] = {
    "idea.weights": "四个浮点数（新颖性,可行性,影响面,合规性），和为 1",
    "retrieval.strategy": "检索策略标识，如 keyword / keyword+topic_boost",
    "ranking.boost": "排序加权系数（0—1 的浮点数）",
}


class RuntimeOverride(Base):
    """运行时覆盖项：key 唯一，value 为 JSON。"""

    __tablename__ = "runtime_overrides"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    value: Mapped[Any] = mapped_column(JSON, nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<RuntimeOverride {self.key}={self.value!r}>"
