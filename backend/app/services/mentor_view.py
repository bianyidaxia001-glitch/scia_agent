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
from app.models.idea import Idea
from app.models.paper import PaperDraft, PaperStatus
from app.models.research import Achievement, TopicPlan
from app.models.review import Review
from app.models.submission import SubmissionRecord, SubmissionStatus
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

    **两个分支都限定 role=member**（2026-11-27 补齐）：
    - admin：口径是"学生进展"，不含 guest 与其他 mentor，同事名单不混进来；
    - mentor：原来只写 `mentor_id == viewer.id`，**没有角色约束** ——
      而 `assign_mentor` 只校验"导师"的角色、不校验"被指派者"的角色，
      所以管理员误把某位导师/管理员挂到另一位导师名下时，
      这个人就会以"学生"身份出现在导师工作台里（幽灵学生）。
    """
    stmt = select(User).where(
        User.status == UserStatus.approved.value,
        User.role == UserRole.member.value,
    )
    if viewer.role != UserRole.admin.value:
        stmt = stmt.where(User.mentor_id == viewer.id)
    return list(db.scalars(stmt.order_by(User.created_at)).all())


def _group_by_owner(
    db: Session,
    model,
    column,
    owner_ids: list[UUID],
    *,
    extra_where: tuple = (),
) -> dict[str, object]:
    """按 owner 分组取聚合值，一次查询代替 N 次，避免学生多时 N+1。

    `extra_where` 用来算「带状态过滤的计数」（如"草稿论文数"）：
    不改签名之外的调用点，默认空元组即原来的行为。
    """
    if not owner_ids:
        return {}
    stmt = (
        select(model.owner_id, column)
        .where(model.owner_id.in_(owner_ids), *extra_where)
        .group_by(model.owner_id)
    )
    rows = db.execute(stmt).all()
    return {str(k): v for k, v in rows}


#: 投稿里算「还在路上」的状态。accepted / rejected 已结束，不该继续催。
_PENDING_SUBMISSION_STATES = (
    SubmissionStatus.submitted.value,
    SubmissionStatus.under_review.value,
    SubmissionStatus.major_revision.value,
    SubmissionStatus.minor_revision.value,
)


def _build_overview_rows(db: Session, students: list[User]) -> list[StudentOverview]:
    """一次算出全部学生的统计。

    ## 为什么要批量（2026-11-27 重写）

    原来是 `[_build_overview_row(db, s) for s in students]` —— 每个学生
    单独查 5 次，学生 30 人就是 150 次查询。而 `_group_by_owner` 本来就
    接受 `owner_ids` 列表、一次能算完所有人，只是这个能力被逐学生调用浪费了。

    现在固定 **11 次查询**，与学生人数无关：6 个计数 + 3 个时间 + 2 个状态计数。

    ## 为什么单个学生也走这条路

    `student_detail()` 只需要一个学生，但为了**不出现第二套口径**，
    传单元素列表进来。两套代码迟早漂移 —— 而这里的漂移表现为
    "列表页和详情页数字不一致"，很难被发现。
    """
    if not students:
        return []

    ids = [s.id for s in students]

    counts: dict[str, dict[str, int]] = {
        "doc": _group_by_owner(db, Document, func.count(Document.id), ids),
        "topic": _group_by_owner(db, TopicPlan, func.count(TopicPlan.id), ids),
        "exp": _group_by_owner(db, ExperimentRecord, func.count(ExperimentRecord.id), ids),
        "idea": _group_by_owner(db, Idea, func.count(Idea.id), ids),
        # B6-1：综述段。放在 idea 之后、paper 之前，与时间轴顺序一致 ——
        # 顺序本身不影响查询，但能让读代码的人一眼对上九段的排布。
        "review": _group_by_owner(db, Review, func.count(Review.id), ids),
        "paper": _group_by_owner(db, PaperDraft, func.count(PaperDraft.id), ids),
        "submission": _group_by_owner(db, SubmissionRecord, func.count(SubmissionRecord.id), ids),
        "achievement": _group_by_owner(db, Achievement, func.count(Achievement.id), ids),
    }

    # 待办类（带状态过滤）：只算"还没结束"的
    draft_papers = _group_by_owner(
        db,
        PaperDraft,
        func.count(PaperDraft.id),
        ids,
        extra_where=(PaperDraft.status == PaperStatus.drafting.value,),
    )
    pending_subs = _group_by_owner(
        db,
        SubmissionRecord,
        func.count(SubmissionRecord.id),
        ids,
        extra_where=(SubmissionRecord.status.in_(_PENDING_SUBMISSION_STATES),),
    )

    lasts = {
        "doc": _group_by_owner(db, Document, func.max(Document.created_at), ids),
        "topic": _group_by_owner(db, TopicPlan, func.max(TopicPlan.created_at), ids),
        "exp": _group_by_owner(db, ExperimentRecord, func.max(ExperimentRecord.created_at), ids),
    }

    def num(table: str, sid: str) -> int:
        return int(counts[table].get(sid) or 0)

    rows: list[StudentOverview] = []
    for student in students:
        sid = str(student.id)
        # 产出时间与登录时间分开算（2026-11-27 · B2 停滞预警）
        #
        # `last_activity_at` 把登录算进"活动"，这对"这人在不在用系统"是对的，
        # 但对"有没有推进"偏乐观：天天登录、一条记录不建的学生会显示成"活跃"，
        # 而那恰好是导师最该找的那类人。所以再给一个只含产出记录的时钟。
        #
        # 两个字段都保留：首页的活动分档用的是 last_activity_at（口径已发布），
        # 这里不动它，避免同一个数字在不同页面含义漂移。
        record_times = [
            _norm(lasts["doc"].get(sid)),
            _norm(lasts["topic"].get(sid)),
            _norm(lasts["exp"].get(sid)),
        ]
        last_record = max((c for c in record_times if c is not None), default=None)
        login = _norm(student.last_login_at)
        candidates = [login, last_record]
        rows.append(
            StudentOverview(
                id=sid,
                username=student.username,
                full_name=student.full_name,
                email=student.email,
                role=student.role,
                document_count=num("doc", sid),
                topic_count=num("topic", sid),
                experiment_count=num("exp", sid),
                idea_count=num("idea", sid),
                review_count=num("review", sid),
                paper_count=num("paper", sid),
                submission_count=num("submission", sid),
                achievement_count=num("achievement", sid),
                draft_paper_count=int(draft_papers.get(sid) or 0),
                pending_submission_count=int(pending_subs.get(sid) or 0),
                last_activity_at=max((c for c in candidates if c is not None), default=None),
                last_record_at=last_record,
            )
        )
    return rows


def overview(db: Session, viewer: User) -> MentorOverviewResponse:
    students = _visible_students(db, viewer)
    rows = _build_overview_rows(db, students)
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
        student=_build_overview_rows(db, [student])[0],
        recent_documents=_recent(db, Document, student.id),
        recent_topics=_recent(db, TopicPlan, student.id),
        recent_experiments=_recent(db, ExperimentRecord, student.id),
    )
