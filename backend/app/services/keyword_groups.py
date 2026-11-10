"""关键词组可见性规则（供检索接口、简报生成、定时任务共同复用）。

单独抽出的原因：可见性条件需要在「检索接口」「简报生成」「定时任务」三处保持一致，
若各自复制一份 SQL 条件，极易出现越权或漏权的偏差。
"""

import uuid

from sqlalchemy import or_, true
from sqlalchemy.orm import Session

from app.models.search import KeywordGroup
from app.models.user import User, UserRole


def visible_condition(user: User):
    """关键词组可见范围的 SQL 条件。

    规则：管理员可见全部；其余用户可见「本人创建的」+「管理员共享的」。
    """
    if user.role == UserRole.admin.value:
        return true()
    return or_(KeywordGroup.owner_id == user.id, KeywordGroup.is_shared.is_(True))


def is_visible(user: User, group: KeywordGroup) -> bool:
    """单个关键词组的可见性判定。"""
    return bool(
        user.role == UserRole.admin.value
        or group.owner_id == user.id
        or group.is_shared
    )


def can_modify(user: User, group: KeywordGroup) -> bool:
    """是否可修改（仅创建者或管理员）。"""
    return user.role == UserRole.admin.value or group.owner_id == user.id


def visible_group_ids(db: Session, user: User) -> list[uuid.UUID]:
    """当前用户可见的全部关键词组 id（定时任务按创建者执行时使用）。"""
    return list(db.scalars(KeywordGroup.__table__.select().with_only_columns(KeywordGroup.id).where(visible_condition(user))).all())
