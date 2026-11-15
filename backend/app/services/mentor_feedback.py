"""导师留言服务：导师写、学生看，两边各自只能碰自己那一侧。

## 权限不变量（三条，缺一条就出问题）

1. **只有「自己名下的学生」能被留言**：mentor 写给学生 A，A 必须
   `mentor_id == 该导师`；admin 可以写给任一已审核会员。越权一律 404——
   与「学生不存在」响应完全一致，不能用 id 枚举别人的学生。
2. **只有收件人能动状态**：`update()` 要求 `feedback.student_id == viewer.id`，
   导师不能替学生点「已办」，其他学生也读不到别人的留言。
3. **收件箱只返回自己收到的**：`inbox()` 的 where 条件固定 `student_id == viewer.id`，
   不接受前端传 id，杜绝越权读取。

## 为什么读学生时也返回未读 / 未办计数

前端在侧栏挂未读角标，每次进页面都要这两个数。放在同一个响应里，
省掉一次额外请求，也避免两个接口口径漂移。
"""

from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.mentor_feedback import (
    MentorFeedback,
    MentorFeedbackKind,
    MentorFeedbackStatus,
)
from app.models.user import User, UserRole, UserStatus, utcnow
from app.schemas.mentor_feedback import (
    MentorFeedbackCreate,
    MentorFeedbackList,
    MentorFeedbackPublic,
    MentorFeedbackUpdate,
)

logger = logging.getLogger(__name__)

_NOT_FOUND = ApiError(404, "STUDENT_NOT_FOUND", "学生不存在或不可见")
_FEEDBACK_NOT_FOUND = ApiError(404, "FEEDBACK_NOT_FOUND", "留言不存在或不可见")

# 列表上限：留言是「意见」不是「聊天记录」，一次给太多前端也没法看
_MAX_ITEMS = 100


def _display_name(user: User | None) -> str:
    """显示名：full_name 优先，退回 username，最后退回「已注销」。"""
    if user is None:
        return "已注销用户"
    return user.full_name or user.username or "未知用户"


def _require_student(db: Session, viewer: User, student_id: UUID) -> User:
    """校验收件人，越权与不存在统一 404。口径与 mentor_view.student_detail 一致。"""
    student = db.get(User, student_id)
    if student is None or student.status != UserStatus.approved.value:
        raise _NOT_FOUND
    if viewer.role == UserRole.admin.value:
        if student.role == UserRole.guest.value:
            raise _NOT_FOUND
        return student
    if student.mentor_id != viewer.id:
        raise _NOT_FOUND
    return student


def _to_public(row: MentorFeedback, mentor: User | None, student: User | None) -> MentorFeedbackPublic:
    return MentorFeedbackPublic(
        id=str(row.id),
        mentor_id=str(row.mentor_id),
        mentor_name=_display_name(mentor),
        student_id=str(row.student_id),
        student_name=_display_name(student),
        kind=row.kind,
        content=row.content,
        status=row.status,
        read_at=row.read_at,
        done_at=row.done_at,
        student_reply=row.student_reply,
        replied_at=row.replied_at,
        created_at=row.created_at,
    )


def _names(db: Session, rows: list[MentorFeedback]) -> dict[str, User]:
    """一次性把涉及的用户取出来，避免逐条 db.get 造成 N+1。"""
    ids = {row.mentor_id for row in rows} | {row.student_id for row in rows}
    if not ids:
        return {}
    users = db.scalars(select(User).where(User.id.in_(ids))).all()
    return {str(u.id): u for u in users}


def _collect(db: Session, rows: list[MentorFeedback]) -> MentorFeedbackList:
    users = _names(db, rows)
    items = [
        _to_public(row, users.get(str(row.mentor_id)), users.get(str(row.student_id)))
        for row in rows
    ]
    return MentorFeedbackList(
        items=items,
        total=len(items),
        unread=sum(1 for row in rows if row.read_at is None),
        pending=sum(1 for row in rows if row.status == MentorFeedbackStatus.pending.value),
    )


def create(
    db: Session, viewer: User, student_id: UUID, payload: MentorFeedbackCreate
) -> MentorFeedbackPublic:
    """导师 / 管理员给学生写一条留言。"""
    student = _require_student(db, viewer, student_id)

    row = MentorFeedback(
        mentor_id=viewer.id,
        student_id=student.id,
        kind=payload.kind.value,
        content=payload.content,
        status=MentorFeedbackStatus.pending.value,
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    logger.info(
        "mentor_feedback.create mentor=%s student=%s kind=%s",
        viewer.id,
        student.id,
        payload.kind.value,
    )
    return _to_public(row, viewer, student)


def list_for_student(db: Session, viewer: User, student_id: UUID) -> MentorFeedbackList:
    """导师侧：某个学生名下的全部留言（自己写的 + 其他导师写的都会出现）。

    刻意不过滤 mentor_id：一个学生换过导师后，新导师也要能看到历史意见，
    否则「前一个导师说过什么」会随换导师消失。
    """
    student = _require_student(db, viewer, student_id)
    rows = list(
        db.scalars(
            select(MentorFeedback)
            .where(MentorFeedback.student_id == student.id)
            .order_by(MentorFeedback.created_at.desc())
            .limit(_MAX_ITEMS)
        ).all()
    )
    return _collect(db, rows)


def inbox(db: Session, viewer: User) -> MentorFeedbackList:
    """学生侧：自己收到的全部留言。where 固定用当前登录人，不接受外部传 id。"""
    rows = list(
        db.scalars(
            select(MentorFeedback)
            .where(MentorFeedback.student_id == viewer.id)
            .order_by(MentorFeedback.created_at.desc())
            .limit(_MAX_ITEMS)
        ).all()
    )
    return _collect(db, rows)


def mark_read(db: Session, viewer: User, feedback_ids: list[UUID] | None = None) -> int:
    """把「自己收到的、还没读过的」留言标记为已读，返回本次影响条数。

    `feedback_ids` 为空表示全部标记（打开收件箱时调用）。传了 id 时
    仍然只作用于自己的留言——多一道 where，越权传别人的 id 也不会生效。
    """
    conditions = [
        MentorFeedback.student_id == viewer.id,
        MentorFeedback.read_at.is_(None),
    ]
    if feedback_ids:
        conditions.append(MentorFeedback.id.in_(feedback_ids))

    rows = list(db.scalars(select(MentorFeedback).where(*conditions)).all())
    if not rows:
        return 0
    now = utcnow()
    for row in rows:
        row.read_at = now
    db.commit()
    return len(rows)


def update(
    db: Session, viewer: User, feedback_id: UUID, payload: MentorFeedbackUpdate
) -> MentorFeedbackPublic:
    """学生回执：标记已读 / 已办。只有收件人本人能改。"""
    row = db.get(MentorFeedback, feedback_id)
    # 不是自己的留言一律按「不存在」处理，避免探测别人的留言是否存在
    if row is None or row.student_id != viewer.id:
        raise _FEEDBACK_NOT_FOUND

    changed = False
    if payload.read is True and row.read_at is None:
        row.read_at = utcnow()
        changed = True
    if payload.status is not None and row.status != payload.status.value:
        row.status = payload.status.value
        row.done_at = utcnow() if payload.status == MentorFeedbackStatus.done else None
        changed = True

    if changed:
        db.commit()
        db.refresh(row)

    student = db.get(User, row.student_id)
    mentor = db.get(User, row.mentor_id)
    return _to_public(row, mentor, student)


def reply(
    db: Session, viewer: User, feedback_id: UUID, content: str
) -> MentorFeedbackPublic:
    """学生对一条留言回话；传空内容表示撤回回复。

    ## 权限

    只有收件人（`student_id == viewer.id`）能回，其他人一律 404，与
    `update()` 同一口径——不能靠 id 探测别人的留言是否存在。

    ## 为什么传空是「撤回」而不是报错

    学生可能写错、或想改口。要求「只能求导师删」讲不通，也不现实。
    传空即清掉 `student_reply` 与 `replied_at` 两列，不留「有时间没内容」的孤儿状态。

    ## 为什么回复不改变 status

    「回了一句」不等于「办完了」。学生可以回「这个我做不了，需要您提供数据」
    而留言仍是待办。所以 status 只由显式的 `update(status=done)` 改，
    这里绝不顺手置 done——那会把「说明困难」变成「假装完成」。
    """
    row = db.get(MentorFeedback, feedback_id)
    if row is None or row.student_id != viewer.id:
        raise _FEEDBACK_NOT_FOUND

    text = content.strip()
    if text:
        row.student_reply = text
        row.replied_at = utcnow()
    else:
        row.student_reply = None
        row.replied_at = None

    db.commit()
    db.refresh(row)

    logger.info(
        "mentor_feedback.reply feedback=%s student=%s len=%s",
        row.id,
        viewer.id,
        len(text),
    )

    student = db.get(User, row.student_id)
    mentor = db.get(User, row.mentor_id)
    return _to_public(row, mentor, student)


def pending_count(db: Session, student_id: UUID) -> int:
    """某个学生未读 + 未办的总数，供前端角标使用。"""
    return (
        db.scalar(
            select(func.count())
            .select_from(MentorFeedback)
            .where(
                MentorFeedback.student_id == student_id,
                or_(
                    MentorFeedback.read_at.is_(None),
                    MentorFeedback.status == MentorFeedbackStatus.pending.value,
                ),
            )
        )
        or 0
    )


def kinds() -> list[dict[str, str]]:
    """类型字典，前端下拉直接用，避免中文映射散落在两个仓库里。"""
    return [
        {"value": MentorFeedbackKind.advice.value, "label": "指导意见"},
        {"value": MentorFeedbackKind.task.value, "label": "待办事项"},
    ]
