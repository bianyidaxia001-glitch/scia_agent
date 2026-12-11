"""投稿台账的服务层（菜单 #10「投稿状态监测」的降级实现）。

## 这个模块做什么、不做什么

**做**：录入投稿、状态流转、分组统计、算审稿周期、跟进逾期提醒。
**不做**：自动抓取期刊系统状态。原因见 `models/submission.py` 顶部说明 ——
各刊系统不同、需登录作者账号、普遍反爬。页面上必须明写状态由用户手动更新，
否则被问「怎么监测的」会答不上来。

## 为什么状态流转单独走一个函数

改元信息和改状态是两件事：前者不需要写历史，后者必须写。混在一个 PATCH 里，
很容易漏掉历史记录，导致「投稿周期」算不出来。分开后从类型上就不可能忘。

## 平均审稿周期为什么设样本门槛

一两条记录算出来的「平均值」没有意义，反而会让页面显示一个看似权威的假数字。
样本少于 `MIN_AVG_SAMPLE` 时返回 `avg_review_days=None` 并在 note 里说明，
这是「宁可不说，也不说错」。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.paper import PaperDraft
from app.models.submission import SubmissionRecord, SubmissionStatus
from app.models.user import User, UserRole
from app.schemas.submission import (
    StatusBucket,
    SubmissionCreateRequest,
    SubmissionStats,
    SubmissionUpdateRequest,
)

logger = logging.getLogger(__name__)

# 平均审稿周期至少要这么多条已结束记录才算
MIN_AVG_SAMPLE = 3

STATUS_LABELS: dict[str, str] = {
    SubmissionStatus.draft.value: "草稿",
    SubmissionStatus.submitted.value: "已提交",
    SubmissionStatus.under_review.value: "外审中",
    SubmissionStatus.major_revision.value: "大修",
    SubmissionStatus.minor_revision.value: "小修",
    SubmissionStatus.accepted.value: "已录用",
    SubmissionStatus.rejected.value: "已拒稿",
    SubmissionStatus.withdrawn.value: "已撤稿",
    SubmissionStatus.other.value: "其他（见原始措辞）",
}

# 算「在审中」的状态集合
ACTIVE_STATUSES: frozenset[str] = frozenset(
    {
        SubmissionStatus.submitted.value,
        SubmissionStatus.under_review.value,
        SubmissionStatus.major_revision.value,
        SubmissionStatus.minor_revision.value,
        SubmissionStatus.other.value,
    }
)

# 算「已结束」的状态集合
CLOSED_STATUSES: frozenset[str] = frozenset(
    {
        SubmissionStatus.accepted.value,
        SubmissionStatus.rejected.value,
        SubmissionStatus.withdrawn.value,
    }
)


# --------------------------------------------------------------------------
# 投稿前检查清单（E2）
# --------------------------------------------------------------------------

#: 固定 6 项。**这是唯一的定义处** —— 前端从接口拿列表渲染，
#: 不在前端再写一遍（本项目头号缺陷是「后端加了一项、前端没入口」，
#: 反过来「前端写死 6 项、后端加到 7 项」也是同一个病）。
#:
#: `hint` 要写「查什么」，不能写「注意格式」这种等于没说的话 ——
#: 清单的价值在于把「投稿前要检查什么」这种模糊焦虑变成可勾的具体动作。
CHECKLIST_ITEMS: tuple[dict[str, str], ...] = (
    {
        "key": "format",
        "label": "格式与模板",
        "hint": "按刊方模板核对：字号、行距、页边距、标题层级、字数上限",
    },
    {
        "key": "figures",
        "label": "图表",
        "hint": "分辨率 ≥300 dpi、图中字体统一、编号连续、正文有引用（图 1、表 2）",
    },
    {
        "key": "references",
        "label": "参考文献",
        "hint": "样式与刊方一致（GB/T 7714 / APA / IEEE），无缺项、无重复、每条都在正文引用",
    },
    {
        "key": "cover_letter",
        "label": "投稿信",
        "hint": "创新点一段、为何适合本刊一句、全体作者同意、未一稿多投声明",
    },
    {
        "key": "ethics",
        "label": "伦理声明",
        "hint": "涉及人体 / 动物 / 知情同意的必须写；不涉及的写明「本研究不涉及」",
    },
    {
        "key": "data",
        "label": "数据可用性",
        "hint": "数据存在哪、能否公开、仓库链接或「索取可得」的理由",
    },
)

CHECKLIST_KEYS: frozenset[str] = frozenset(item["key"] for item in CHECKLIST_ITEMS)


def normalize_checklist(raw: Any) -> dict[str, bool]:
    """把库里的 JSON 收敛成 `{合法 key: bool}`。

    做三件事，都是为了让前端不必防御：
    1. 丢掉不认识的 key（改过常量后老数据里可能残留）；
    2. 把真值统一成 `bool`（历史数据可能是 `1` / `"true"`）；
    3. 只保留**已勾选**的项 —— 未勾选就是缺 key，没必要存 false。
    """
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): bool(value)
        for key, value in raw.items()
        if str(key) in CHECKLIST_KEYS and bool(value)
    }


def checklist_state(checklist: Any) -> dict[str, Any]:
    """给前端的一整块清单状态：条目定义 + 勾选情况 + 完成度。"""
    checked = normalize_checklist(checklist)
    done = len(checked)
    total = len(CHECKLIST_ITEMS)
    return {
        "checklist_items": [
            {
                "key": item["key"],
                "label": item["label"],
                "hint": item["hint"],
                "done": checked.get(item["key"], False),
            }
            for item in CHECKLIST_ITEMS
        ],
        "checklist_done": done,
        "checklist_total": total,
        # 是否「可以提交」由前端结合 status 决定：草稿全勾 = 可提交，
        # 返修全勾 = 可再投。后端只回答「6 项是否都勾了」这个客观问题。
        "checklist_ready": done == total,
    }


def update_checklist(
    db: Session, record: SubmissionRecord, items: dict[str, bool]
) -> SubmissionRecord:
    """合并勾选状态。只改传来的 key，其余保持不变。

    **合并而不是覆盖**：两个标签页各勾一项时，覆盖式 PUT 会丢掉另一项。
    前端每次只发被点的那一项（或「全部勾选」时的整批），后端并进去。
    """
    unknown = sorted(set(items) - CHECKLIST_KEYS)
    if unknown:
        raise ApiError(
            400,
            "CHECKLIST_UNKNOWN_KEY",
            f"未知的检查项：{', '.join(unknown)}",
        )

    current = normalize_checklist(record.checklist)
    for key, done in items.items():
        if done:
            current[key] = True
        else:
            # 取消勾选 = 从字典里删掉，保持「只存 true」的表示法
            current.pop(key, None)

    record.checklist = current
    db.commit()
    db.refresh(record)
    return record


def _is_admin(user: User) -> bool:
    return user.role == UserRole.admin


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(dt: datetime | None) -> datetime | None:
    """把朴素 datetime 当作 UTC（SQLite 取回来可能没带时区）。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


# --------------------------------------------------------------------------
# 权限
# --------------------------------------------------------------------------


def get_owned_record(
    db: Session, record_id: uuid.UUID, user: User
) -> SubmissionRecord:
    """取记录并校验归属。越权一律按不存在处理，不暴露存在性。

    **读**：详情 / 导出；写路径（改状态）另用严格 owner 判定。
    """
    record = db.get(SubmissionRecord, record_id)
    if record is None:
        raise ApiError(404, "SUBMISSION_NOT_FOUND", "投稿记录不存在")
    if record.owner_id != user.id and not _is_admin(user):
        raise ApiError(404, "SUBMISSION_NOT_FOUND", "投稿记录不存在")
    return record


# --------------------------------------------------------------------------
# 计算字段
# --------------------------------------------------------------------------


def compute_review_days(record: SubmissionRecord) -> int | None:
    """投稿到「现在」或「决定日」的天数。

    未投稿（没填 submitted_at）返回 None —— 不假设投稿时间，不编数字。
    """
    start = _as_aware(record.submitted_at)
    if start is None:
        return None
    end = _as_aware(record.decided_at)
    if end is None:
        if record.status in CLOSED_STATUSES:
            # 已结束但没填决定时间：用最后一条历史的时间
            history = record.status_history or []
            if history:
                try:
                    end = datetime.fromisoformat(str(history[-1].get("at")))
                    end = _as_aware(end)
                except (ValueError, TypeError):
                    end = None
        if end is None:
            end = _now()
    delta = end - start
    return max(0, delta.days)


def is_overdue(record: SubmissionRecord) -> bool:
    """是否已过跟进时间且状态仍在进行中。"""
    follow = _as_aware(record.next_follow_up_at)
    if follow is None:
        return False
    if record.status in CLOSED_STATUSES or record.is_archived:
        return False
    return follow < _now()


# --------------------------------------------------------------------------
# CRUD
# --------------------------------------------------------------------------


def create_record(
    db: Session, user: User, payload: SubmissionCreateRequest
) -> SubmissionRecord:
    """新建投稿记录。

    若给了 `paper_draft_id`，校验草稿可访问；并顺手把草稿标题同步过来
    （用户可能只选了草稿没重填标题）。
    """
    paper_title = payload.paper_title.strip()
    if payload.paper_draft_id is not None:
        draft = db.get(PaperDraft, payload.paper_draft_id)
        if draft is None:
            raise ApiError(400, "PAPER_DRAFT_NOT_FOUND", "关联的论文草稿不存在")
        if draft.owner_id != user.id and not _is_admin(user):
            raise ApiError(400, "PAPER_DRAFT_NOT_FOUND", "关联的论文草稿不存在")

    history: list[dict[str, Any]] = []
    if payload.status != SubmissionStatus.draft:
        history.append(
            {
                "from": None,
                "to": payload.status.value,
                "at": _now().isoformat(),
                "note": "创建时设定",
            }
        )

    record = SubmissionRecord(
        owner_id=user.id,
        paper_draft_id=payload.paper_draft_id,
        paper_title=paper_title,
        venue=payload.venue.strip(),
        venue_type=payload.venue_type,
        status=payload.status.value,
        status_raw=payload.status_raw,
        submitted_at=payload.submitted_at,
        next_follow_up_at=payload.next_follow_up_at,
        status_history=history,
        is_archived=False,
        notes=payload.notes,
    )
    # 已提交及之后的状态，没填投稿时间就用现在兜底
    # （用户显然是投了之后才来记这一笔，空着会让审稿周期算不出来）
    if payload.status != SubmissionStatus.draft and record.submitted_at is None:
        record.submitted_at = _now()

    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def update_record(
    db: Session, record: SubmissionRecord, payload: SubmissionUpdateRequest
) -> SubmissionRecord:
    """改元信息。状态不经这里改（要走 transition 才能留下历史）。"""
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        if field == "paper_title" and value is not None:
            record.paper_title = str(value).strip()
        elif field == "venue" and value is not None:
            record.venue = str(value).strip()
        else:
            setattr(record, field, value)
    db.commit()
    db.refresh(record)
    return record


def transition_status(
    db: Session,
    record: SubmissionRecord,
    *,
    new_status: SubmissionStatus,
    status_raw: str | None = None,
    note: str | None = None,
    decided_at: datetime | None = None,
    next_follow_up_at: datetime | None = None,
) -> SubmissionRecord:
    """状态流转，写一条历史。

    同一个状态重复设置不写历史（避免历史里堆满「外审中 → 外审中」），
    但仍允许更新备注与原始措辞。
    """
    old_status = record.status
    changed = old_status != new_status.value

    if changed:
        history = list(record.status_history or [])
        history.append(
            {
                "from": old_status,
                "to": new_status.value,
                "at": _now().isoformat(),
                "note": note,
            }
        )
        record.status_history = history
        record.status = new_status.value

    if status_raw is not None:
        record.status_raw = status_raw

    # 进入已结束状态时记决定时间
    if new_status in CLOSED_STATUSES:
        record.decided_at = decided_at or _as_aware(record.decided_at) or _now()
    elif decided_at is not None:
        record.decided_at = decided_at

    if next_follow_up_at is not None:
        record.next_follow_up_at = next_follow_up_at

    # 从草稿变成已提交，且没记投稿时间：用现在兜底
    if (
        record.submitted_at is None
        and new_status != SubmissionStatus.draft
    ):
        record.submitted_at = _now()

    db.commit()
    db.refresh(record)
    return record


def delete_record(db: Session, record: SubmissionRecord) -> None:
    db.delete(record)
    db.commit()


# --------------------------------------------------------------------------
# 查询
# --------------------------------------------------------------------------


def list_records(
    db: Session,
    user: User,
    *,
    page: int = 1,
    page_size: int = 20,
    status: SubmissionStatus | None = None,
    include_archived: bool = False,
    keyword: str | None = None,
    project_id: uuid.UUID | None = None,
    uncategorized: bool = False,
) -> tuple[list[SubmissionRecord], int]:
    """分页列记录。管理员看全部，其他人只看自己的。可按课题过滤（三态）。"""
    stmt = select(SubmissionRecord)
    count_stmt = select(func.count()).select_from(SubmissionRecord)

    conditions = []
    if not _is_admin(user):
        conditions.append(SubmissionRecord.owner_id == user.id)
    if status is not None:
        conditions.append(SubmissionRecord.status == status.value)
    if not include_archived:
        conditions.append(SubmissionRecord.is_archived.is_(False))
    if keyword:
        like = f"%{keyword.strip()}%"
        conditions.append(
            SubmissionRecord.paper_title.ilike(like) | SubmissionRecord.venue.ilike(like)
        )

    # 课题过滤：这里 conditions 是一次性消费给两个 stmt 的，加进去就两边都生效
    from app.services import project_scope

    pid, only_unc = project_scope.resolve_project_scope(
        project_id=project_id, uncategorized=uncategorized
    )
    if pid is not None:
        conditions.append(SubmissionRecord.project_id == pid)
    elif only_unc:
        conditions.append(SubmissionRecord.project_id.is_(None))

    for cond in conditions:
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = db.scalar(count_stmt) or 0
    stmt = stmt.order_by(SubmissionRecord.updated_at.desc())
    stmt = stmt.offset((page - 1) * page_size).limit(page_size)
    return list(db.scalars(stmt).all()), total


def compute_stats(db: Session, user: User) -> SubmissionStats:
    """按状态分组统计 + 平均审稿周期。

    口径写在返回的 `note` 里，页面上可以直接显示，避免「这个数字怎么算的」说不清。
    """
    stmt = select(SubmissionRecord)
    if not _is_admin(user):
        stmt = stmt.where(SubmissionRecord.owner_id == user.id)
    records = list(db.scalars(stmt).all())

    buckets: dict[str, int] = {}
    for record in records:
        buckets[record.status] = buckets.get(record.status, 0) + 1

    by_status = [
        StatusBucket(
            status=SubmissionStatus(value),
            label=STATUS_LABELS.get(value, value),
            count=count,
        )
        for value, count in sorted(buckets.items(), key=lambda kv: -kv[1])
    ]

    active = sum(1 for r in records if r.status in ACTIVE_STATUSES)
    archived = sum(1 for r in records if r.is_archived)
    overdue = sum(1 for r in records if is_overdue(r))

    # 平均审稿周期：只统计已结束且有投稿时间的记录
    spans: list[int] = []
    for record in records:
        if record.status not in CLOSED_STATUSES:
            continue
        days = compute_review_days(record)
        if days is not None:
            spans.append(days)

    if len(spans) >= MIN_AVG_SAMPLE:
        avg: float | None = round(sum(spans) / len(spans), 1)
        note = (
            f"平均审稿周期基于 {len(spans)} 条已结束投稿计算"
            f"（投稿日 → 决定日，取整到天）。"
        )
    else:
        avg = None
        note = (
            f"已结束投稿只有 {len(spans)} 条，不足 {MIN_AVG_SAMPLE} 条，"
            "不计算平均审稿周期（样本太少算出的平均值没有参考价值）。"
        )

    note += " 状态由用户手动更新，本期不做自动抓取。"

    return SubmissionStats(
        total=len(records),
        active=active,
        archived=archived,
        by_status=by_status,
        avg_review_days=avg,
        avg_sample_size=len(spans),
        overdue=overdue,
        note=note,
    )


def decorate(record: SubmissionRecord) -> dict[str, Any]:
    """把计算字段拼进响应。接口层 `_to_public` 用它补字段。"""
    return {
        "review_days": compute_review_days(record),
        "status_label": STATUS_LABELS.get(record.status, record.status),
        "is_overdue": is_overdue(record),
        **checklist_state(record.checklist),
    }
