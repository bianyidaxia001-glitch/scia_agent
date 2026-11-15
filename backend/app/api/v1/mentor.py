"""导师与学生交互接口（菜单 #13 第二阶段）。

四个端点，两侧权限各自收紧：

| 方法 | 路径 | 谁能用 | 说明 |
|---|---|---|---|
| POST | `/mentor/students/{id}/feedback` | mentor / admin | 给学生写留言 |
| GET  | `/mentor/students/{id}/feedback` | mentor / admin | 看某个学生的历史留言 |
| GET  | `/mentor/inbox` | 任意登录用户 | 自己收到的留言（学生用） |
| PATCH| `/mentor/inbox/{feedback_id}` | 收件人本人 | 标记已读 / 已办 |

**为什么不复用 `/admin/mentor/*`**：那一组挂把在 `/admin` 前缀下，语义是「管理员视角」。
学生收件箱不是管理功能，塞进去会让权限边界看起来比实际更宽。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models.audit import AuditAction
from app.models.user import User, UserRole
from app.schemas.mentor_feedback import (
    MentorFeedbackCreate,
    MentorFeedbackList,
    MentorFeedbackPublic,
    MentorFeedbackReply,
    MentorFeedbackUpdate,
)
from app.services import mentor_feedback as service
from app.services.audit import record_audit

router = APIRouter(prefix="/mentor", tags=["导师与学生交互"])

# 写留言 / 看学生留言：只有导师与管理员
require_mentor_write = require_roles(UserRole.mentor, UserRole.admin)


@router.post(
    "/students/{student_id}/feedback",
    response_model=MentorFeedbackPublic,
    summary="导师给学生写留言",
)
def create_feedback(
    student_id: uuid.UUID,
    payload: MentorFeedbackCreate,
    request: Request,
    viewer: User = Depends(require_mentor_write),
    db: Session = Depends(get_db),
) -> MentorFeedbackPublic:
    """给学生留一条指导意见或待办事项。

    越权（不是自己名下的学生）返回 404，与「学生不存在」响应一致，
    不能用 id 枚举其他导师的学生。
    """
    result = service.create(db, viewer, student_id, payload)
    record_audit(
        db,
        action=AuditAction.mentor_feedback_create,
        actor=viewer,
        target_type="mentor_feedback",
        target_id=result.id,
        reason=f"给学生 {result.student_name} 留言：{payload.kind.value}",
        detail={"student_id": result.student_id, "kind": payload.kind.value},
        request=request,
    )
    return result


@router.get(
    "/students/{student_id}/feedback",
    response_model=MentorFeedbackList,
    summary="某个学生的历史留言",
)
def list_student_feedback(
    student_id: uuid.UUID,
    viewer: User = Depends(require_mentor_write),
    db: Session = Depends(get_db),
) -> MentorFeedbackList:
    """导师侧看这个学生收到过的全部留言（含其他导师写的），按时间倒序。"""
    return service.list_for_student(db, viewer, student_id)


@router.get("/inbox", response_model=MentorFeedbackList, summary="我收到的导师留言")
def my_inbox(
    viewer: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MentorFeedbackList:
    """学生收件箱。只返回 `student_id == 当前登录人` 的留言，不接受外部传 id。"""
    return service.inbox(db, viewer)


@router.patch(
    "/inbox/{feedback_id}",
    response_model=MentorFeedbackPublic,
    summary="标记已读 / 已办",
)
def update_feedback(
    feedback_id: uuid.UUID,
    payload: MentorFeedbackUpdate,
    request: Request,
    viewer: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MentorFeedbackPublic:
    """学生回执。只有收件人本人能改；不是自己的留言返回 404。"""
    result = service.update(db, viewer, feedback_id, payload)
    record_audit(
        db,
        action=AuditAction.mentor_feedback_update,
        actor=viewer,
        target_type="mentor_feedback",
        target_id=result.id,
        reason=f"留言状态更新为 {result.status}",
        detail={"read": payload.read, "status": payload.status.value if payload.status else None},
        request=request,
    )
    return result


@router.post(
    "/inbox/{feedback_id}/reply",
    response_model=MentorFeedbackPublic,
    summary="学生回复导师留言",
)
def reply_feedback(
    feedback_id: uuid.UUID,
    payload: MentorFeedbackReply,
    request: Request,
    viewer: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MentorFeedbackPublic:
    """学生对一条留言回话；传空内容表示撤回回复。

    补这条接口的原因：11.13 学长要求「导师和学生之间还要做这个沟通」。
    原先只有「导师写 → 学生标已办」，是单向通知——学生有疑问没法问回去。

    注意 **回复不改变 status**：回一句「这个需要您提供数据」不等于办完，
    状态只由 PATCH 显式改。
    """
    result = service.reply(db, viewer, feedback_id, payload.content)
    record_audit(
        db,
        action=AuditAction.mentor_feedback_reply,
        actor=viewer,
        target_type="mentor_feedback",
        target_id=result.id,
        reason=(
            f"学生回复导师留言（{len(result.student_reply or '')} 字）"
            if result.student_reply
            else "学生撤回对导师留言的回复"
        ),
        detail={"replied": result.student_reply is not None},
        request=request,
    )
    return result


@router.post("/inbox/read-all", summary="全部标记已读")
def read_all(
    ids: list[uuid.UUID] | None = Query(
        default=None, description="只标记这些 id；不传则标记全部未读"
    ),
    viewer: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """打开收件箱时批量标记已读。只作用于当前登录人自己的留言。"""
    return {"updated": service.mark_read(db, viewer, ids)}
