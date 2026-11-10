"""运行时覆盖项的读写（FR4.3 迭代结果落地 / FR4.4 可回滚）。

规则：
- 只接受白名单键（`ALLOWED_OVERRIDE_KEYS`），否则 422，避免变成任意配置注入口；
- 值必须可 JSON 序列化；`idea.weights` 额外校验为 4 个非负浮点数且和为 1；
- 写入即写审计，回滚即恢复上一值（无上一值则删除，退回环境变量默认）。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.override import ALLOWED_OVERRIDE_KEYS, RuntimeOverride

logger = logging.getLogger(__name__)

IDEA_WEIGHTS_KEY = "idea.weights"


def get_value(db: Session, key: str) -> Any | None:
    """读取覆盖值；不存在返回 None。"""
    row = db.scalar(select(RuntimeOverride).where(RuntimeOverride.key == key))
    return None if row is None else row.value


def idea_weights(db: Session) -> list[float] | None:
    """读取生效的 Idea 四维权重；无覆盖或值非法时返回 None（调用方退回环境变量默认）。"""
    value = get_value(db, IDEA_WEIGHTS_KEY)
    if not isinstance(value, list) or len(value) != 4:
        return None
    try:
        weights = [float(item) for item in value]
    except (TypeError, ValueError):
        logger.warning("运行时权重覆盖值非法，已忽略：%r", value)
        return None
    if any(item < 0 for item in weights) or sum(weights) <= 0:
        logger.warning("运行时权重覆盖值非法，已忽略：%r", value)
        return None
    return weights


def validate_value(key: str, value: Any) -> Any:
    """校验并归一化覆盖值。"""
    if key not in ALLOWED_OVERRIDE_KEYS:
        raise ApiError(
            422,
            "OVERRIDE_KEY_NOT_ALLOWED",
            f"不支持覆盖配置项 {key}；允许的键：{', '.join(sorted(ALLOWED_OVERRIDE_KEYS))}",
        )

    if key == IDEA_WEIGHTS_KEY:
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            raise ApiError(422, "INVALID_OVERRIDE_VALUE", "idea.weights 必须是 4 个浮点数")
        try:
            weights = [round(float(item), 4) for item in value]
        except (TypeError, ValueError) as exc:
            raise ApiError(422, "INVALID_OVERRIDE_VALUE", "idea.weights 必须是 4 个浮点数") from exc
        if any(item < 0 for item in weights) or abs(sum(weights) - 1.0) > 1e-6:
            raise ApiError(422, "INVALID_OVERRIDE_VALUE", "idea.weights 必须非负且和为 1")
        return weights

    if key == "ranking.boost":
        try:
            boost = float(value)
        except (TypeError, ValueError) as exc:
            raise ApiError(422, "INVALID_OVERRIDE_VALUE", "ranking.boost 必须是 0—1 的浮点数") from exc
        if not 0.0 <= boost <= 1.0:
            raise ApiError(422, "INVALID_OVERRIDE_VALUE", "ranking.boost 必须是 0—1 的浮点数")
        return round(boost, 4)

    if key == "retrieval.strategy":
        text = str(value).strip()
        if not text:
            raise ApiError(422, "INVALID_OVERRIDE_VALUE", "retrieval.strategy 不能为空")
        return text[:64]

    return value


def set_value(db: Session, *, key: str, value: Any, actor_id: uuid.UUID | None) -> tuple[Any | None, Any]:
    """写入覆盖值，返回 (上一值, 新值)。"""
    normalized = validate_value(key, value)
    row = db.scalar(select(RuntimeOverride).where(RuntimeOverride.key == key))
    previous = None if row is None else row.value
    if row is None:
        db.add(RuntimeOverride(key=key, value=normalized, updated_by=actor_id))
    else:
        row.value = normalized
        row.updated_by = actor_id
    db.commit()
    return previous, normalized


def restore_value(db: Session, *, key: str, previous: Any | None, actor_id: uuid.UUID | None) -> None:
    """回滚：有上一值则恢复，无上一值则删除（退回环境变量默认）。"""
    row = db.scalar(select(RuntimeOverride).where(RuntimeOverride.key == key))
    if previous is None:
        if row is not None:
            db.delete(row)
        db.commit()
        return
    if row is None:
        db.add(RuntimeOverride(key=key, value=previous, updated_by=actor_id))
    else:
        row.value = previous
        row.updated_by = actor_id
    db.commit()
