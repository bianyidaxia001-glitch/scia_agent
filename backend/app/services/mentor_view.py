"""导师工作台的数据服务。

权限边界刻意与文献/实验的 get_visible 分开：
- 这里只输出「统计数字 + 最近记录标题」，不输出正文内容；
- 学生数据内容仍走 get_visible 的归属/可见性判断，mentor 角色不因此
  获得读取学生正文的能力；
- 越权（导师查非自己名下学生）返回 404 而不是 403——不泄露该学生是否存在。
"""

from __future__ import annotations

import logging
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.document import Document
from app.models.experiment import ExperimentRecord
from app.models.research import TopicPlan
from app.models.user import User, UserRole, UserStatus
from app.schemas.mentor import (
    MentorOverviewResponse,
    RecentItem,
    StudentDetailResponse,
    StudentOverview,
)

logger = logging.getLogger(__name__)

_RECENT_LIMIT = 10

_NOT_FOUND = ApiError(404, "STUDENT_NOT_FOUND", "学生不存在或不可见")


def _norm(dt: datetime | None) -> datetime | None:
    """统一成 naive 再比较。

    SQLite 读回来的 datetime 都是 naive，但 last_login_at 若在应用层
    直接用 utcnow（aware）写入后未刷新读回，可能混入 aware 对象；
    直接比较会抛 TypeError，先剥掉 tzinfo。
    """
    if dt is None:
        return None
    return dt.replace(tzinfo=None) if dt.tzinfo else dt


def _visible_students(db: Session, viewer: User) -> list[User]:
    """mentor 只看名下学生；admin 看全部已审核会员。

    admin 的口径是 role=member（学生），不含 guest 与其他 mentor——
    管理员看的是「学生进展」，同事名单不混进来。
    """
    stmt = select(User).where(User.status == UserStatus.approved.value)
    if viewer.role == UserRole.admin.value:
        stmt = stmt.where(User.role == UserRole.member.value)
    else:
        stmt = stmt.where(User.mentor_id == viewer.id)
    return list(db.scalars(stmt.order_by(User.created_at)).all())


def _group_by_owner(db: Session, model, column, owner_ids: list[UUID]) -> dict[str, object]:
    """按 owner 分组取聚合值，一次查询代替 N 次，避免学生多时 N+1。"""
    if not owner_ids:
        return {}
    rows = db.execute(
        select(model.owner_id, column)
        .where(model.owner_id.in_(owner_ids))
        .group_by(model.owner_id)
    ).all()
    return {str(k): v for k, v in rows}


def _build_overview_row(db: Session, student: User) -> StudentOverview:
    ids = [student.id]
    doc_n = _group_by_owner(db, Document, func.count(Document.id), ids).get(str(student.id), 0)
    topic_n = _group_by_owner(db, TopicPlan, func.count(TopicPlan.id), ids).get(str(student.id), 0)
    exp_n = _group_by_owner(
        db, ExperimentRecord, func.count(ExperimentRecord.id), ids
    ).get(str(student.id), 0)
    doc_last = _group_by_owner(db, Document, func.max(Document.created_at), ids).get(
        str(student.id)
    )
    topic_last = _group_by_owner(db, TopicPlan, func.max(TopicPlan.created_at), ids).get(
        str(student.id)
    )
    exp_last = _group_by_owner(
        db, ExperimentRecord, func.max(ExperimentRecord.created_at), ids
    ).get(str(student.id))

    candidates = [
        _norm(student.last_login_at),
        _norm(doc_last),
        _norm(topic_last),
        _norm(exp_last),
    ]
    last_activity = max((c for c in candidates if c is not None), default=None)

    return StudentOverview(
        id=str(student.id),
        username=student.username,
        full_name=student.full_name,
        email=student.email,
        role=student.role,
        document_count=doc_n,
        topic_count=topic_n,
        experiment_count=exp_n,
        last_activity_at=last_activity,
    )


def overview(db: Session, viewer: User) -> MentorOverviewResponse:
    students = _visible_students(db, viewer)
    rows = [_build_overview_row(db, s) for s in students]
    return MentorOverviewResponse(students=rows, total=len(rows))


def _recent(db: Session, model, owner_id: UUID) -> list[RecentItem]:
    rows = db.scalars(
        select(model)
        .where(model.owner_id == owner_id)
        .order_by(model.created_at.desc())
        .limit(_RECENT_LIMIT)
    ).all()
    return [
        RecentItem(
            id=str(r.id),
            title=r.title,
            created_at=r.created_at,
            status=getattr(r, "status", None),
        )
        for r in rows
    ]


def student_detail(db: Session, viewer: User, student_id: UUID) -> StudentDetailResponse:
    """单个学生明细。

    越权/不存在统一 404：导师 A 探测导师 B 的学生 id，得到的响应和
    「这个 id 根本没有用户」一模一样，无法枚举。
    """
    student = db.get(User, student_id)
    if student is None or student.status != UserStatus.approved:
        raise _NOT_FOUND
    if viewer.role != UserRole.admin.value and student.mentor_id != viewer.id:
        raise _NOT_FOUND
    if viewer.role == UserRole.admin.value and student.role == UserRole.guest.value:
        # admin 也不看访客（guest 连自己的数据都不该有）
        raise _NOT_FOUND

    return StudentDetailResponse(
        student=_build_overview_row(db, student),
        recent_documents=_recent(db, Document, student.id),
        recent_topics=_recent(db, TopicPlan, student.id),
        recent_experiments=_recent(db, ExperimentRecord, student.id),
    )
