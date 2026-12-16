"""组会一页纸（P6，2026-12-16）——**纯查询聚合，不写库、不调模型**。

## 它是什么

学生打开「本周小结」，**一屏**看到这段时间（7 天 / 30 天）里：

| 项 | 口径 | 来源 |
|---|---|---|
| 读了几篇 | 窗口内**有笔记或标注的文献**（去重） | `document_notes` ∪ `document_annotations` |
| 记了几条 | 窗口内新增笔记数 + 标注数 | 同上 |
| 生成了什么 | 窗口内新增：综述 / 选题方案 / 研究方案 / 论文草稿 / 文献矩阵 / 答辩模拟 / 开题报告 | 各表 `created_at` |
| 实验进展 | 窗口内**有更新**的实验（按状态拆分） | `experiment_records.updated_at` |
| 新入库 | 窗口内新入库的文献数 | `documents.created_at`（未删） |

## 「读了几篇」为什么按笔记 / 标注算

系统**没有「打开过」的记录**（`documents` 无 `read_at`，见 `schemas/achievement.py`
那段注释）。所以这里的「读」只能按**留下的痕迹**算：窗内有笔记或标注的文献。
这句话必须写在 `note` 里 —— 不然用户会以为系统在统计打开次数。

## 为什么把纯文本也放后端生成

前端要的是一段能复制的字。文案放后端只写一份，`text` 可以直接被单测钉住；
前端只负责显示 + 复制，不再拼字符串（两处拼必然出现两套措辞）。

## 时间窗口

`since = now(UTC) - days`；展示的「12-09 ~ 12-16」是**本地日期**（`astimezone()`），
与 `paper_stats._local_date` 同一口径（UTC 存、本地显示）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.annotation import DocumentAnnotation
from app.models.defense import DefenseSet
from app.models.document import Document
from app.models.experiment import ExperimentRecord
from app.models.idea import Idea
from app.models.matrix import DocMatrix
from app.models.note import DocumentNote
from app.models.paper import PaperDraft
from app.models.proposal import ProposalReport
from app.models.research import TopicPlan
from app.models.review import Review
from app.models.user import User

#: 允许的时间窗（天）。前端只给 7 / 30 两个按钮，但接口不写死。
MIN_DAYS = 1
MAX_DAYS = 90

#: 实验状态的固定顺序与中文名（与 `ExperimentView` 的四个状态一致）
EXPERIMENT_STATUS_LABELS: tuple[tuple[str, str], ...] = (
    ("planning", "计划中"),
    ("running", "进行中"),
    ("finished", "已完成"),
    ("failed", "失败"),
)

#: 固定说明：把「读」的口径写清楚（前端原样显示）
WEEKLY_NOTE = (
    "「读」按窗口内留下笔记或标注的文献算 —— 系统不记录「打开过」。"
    "没有记录的项目不列。"
)


def _count(db: Session, stmt) -> int:
    return int(db.scalar(stmt) or 0)


def _local(moment: datetime) -> datetime:
    """UTC（或 naive=UTC）→ 本地时区。展示日期用。"""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone()


def _short_date(moment: datetime) -> str:
    return _local(moment).strftime("%m-%d")


# ---------------------------------------------------------------------------
# 各块统计
# ---------------------------------------------------------------------------


def _reading(db: Session, user: User, since: datetime) -> dict[str, int]:
    """读 / 记：窗口内有笔记或标注的文献数（去重）、笔记数、标注数。"""
    notes = _count(
        db,
        select(func.count())
        .select_from(DocumentNote)
        .where(DocumentNote.owner_id == user.id, DocumentNote.created_at >= since),
    )
    annotations = _count(
        db,
        select(func.count())
        .select_from(DocumentAnnotation)
        .where(
            DocumentAnnotation.owner_id == user.id,
            DocumentAnnotation.created_at >= since,
        ),
    )
    note_docs = set(
        db.scalars(
            select(DocumentNote.document_id)
            .where(DocumentNote.owner_id == user.id, DocumentNote.created_at >= since)
            .distinct()
        ).all()
    )
    annotation_docs = set(
        db.scalars(
            select(DocumentAnnotation.document_id)
            .where(
                DocumentAnnotation.owner_id == user.id,
                DocumentAnnotation.created_at >= since,
            )
            .distinct()
        ).all()
    )
    return {"documents": len(note_docs | annotation_docs), "notes": notes, "annotations": annotations}


def _documents_added(db: Session, user: User, since: datetime) -> int:
    """窗口内新入库（未删）的文献数。"""
    return _count(
        db,
        select(func.count())
        .select_from(Document)
        .where(
            Document.owner_id == user.id,
            Document.created_at >= since,
            Document.deleted_at.is_(None),
        ),
    )


def _generated(db: Session, user: User, since: datetime) -> dict[str, int]:
    """窗口内新增的 7 类产出（各表 `created_at >= since` 且属于本人）。"""
    models: tuple[tuple[str, Any], ...] = (
        ("reviews", Review),
        ("topic_plans", TopicPlan),
        ("ideas", Idea),
        ("paper_drafts", PaperDraft),
        ("doc_matrices", DocMatrix),
        ("defense_sets", DefenseSet),
        ("proposal_reports", ProposalReport),
    )
    out: dict[str, int] = {}
    for key, model in models:
        out[key] = _count(
            db,
            select(func.count())
            .select_from(model)
            .where(model.owner_id == user.id, model.created_at >= since),
        )
    return out


def _experiments(db: Session, user: User, since: datetime) -> dict[str, Any]:
    """窗口内有更新（`updated_at >= since`）的实验，按状态分组。"""
    rows = db.execute(
        select(ExperimentRecord.status, func.count())
        .where(ExperimentRecord.owner_id == user.id, ExperimentRecord.updated_at >= since)
        .group_by(ExperimentRecord.status)
    ).all()
    counted = {str(row[0]): int(row[1]) for row in rows}
    by_status = {key: counted.get(key, 0) for key, _label in EXPERIMENT_STATUS_LABELS}
    # 未知状态（将来新增的）也要算进总数，不能悄悄丢掉
    for key, value in counted.items():
        if key not in by_status:
            by_status[key] = value
    return {"touched": sum(counted.values()), "by_status": by_status}


# ---------------------------------------------------------------------------
# 纯文本（可复制的一页纸）
# ---------------------------------------------------------------------------

#: 生成项的中文名与量词（顺序即文案里的顺序）
_GENERATED_LABELS: tuple[tuple[str, str, str], ...] = (
    ("reviews", "综述", "份"),
    ("topic_plans", "选题方案", "个"),
    ("ideas", "研究方案", "条"),
    ("paper_drafts", "论文草稿", "篇"),
    ("doc_matrices", "文献矩阵", "张"),
    ("defense_sets", "答辩模拟", "份"),
    ("proposal_reports", "开题报告", "份"),
)


def _generated_text(generated: dict[str, int]) -> str:
    parts = [
        f"{label} {generated.get(key, 0)} {unit}"
        for key, label, unit in _GENERATED_LABELS
        if generated.get(key, 0) > 0
    ]
    return "、".join(parts) if parts else "无"


def _experiments_text(experiments: dict[str, Any]) -> str:
    touched = int(experiments.get("touched", 0))
    if touched == 0:
        return "无更新"
    by_status = experiments.get("by_status") or {}
    parts = [
        f"{label} {by_status.get(key, 0)}"
        for key, label in EXPERIMENT_STATUS_LABELS
        if by_status.get(key, 0) > 0
    ]
    unknown = sum(
        value
        for key, value in by_status.items()
        if key not in {k for k, _ in EXPERIMENT_STATUS_LABELS}
    )
    if unknown > 0:
        parts.append(f"其他 {unknown}")
    return f"{touched} 个有更新（{'、'.join(parts)}）"


def build_text(
    *,
    days: int,
    since: datetime,
    until: datetime,
    reading: dict[str, int],
    documents_added: int,
    generated: dict[str, int],
    experiments: dict[str, Any],
) -> str:
    """把统计结果拼成一页纸（纯文本）。**纯函数**，单测直接调它。"""
    lines = [
        f"组会一页纸 · 近 {days} 天（{_short_date(since)} ~ {_short_date(until)}）",
        "",
        f"读：{reading['documents']} 篇有笔记或标注",
        f"记：{reading['notes']} 条笔记，{reading['annotations']} 条标注",
        f"生成：{_generated_text(generated)}",
        f"实验：{_experiments_text(experiments)}",
        f"新入库：{documents_added} 篇",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def build_weekly(db: Session, *, user: User, days: int = 7) -> dict[str, Any]:
    """组会一页纸的完整结果（结构化 + 纯文本）。

    `days` 由路由层校验（1..90）；这里只做聚合。
    """
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)

    reading = _reading(db, user, since)
    documents_added = _documents_added(db, user, since)
    generated = _generated(db, user, since)
    experiments = _experiments(db, user, since)
    text = build_text(
        days=days,
        since=since,
        until=now,
        reading=reading,
        documents_added=documents_added,
        generated=generated,
        experiments=experiments,
    )
    empty = (
        reading["documents"] == 0
        and reading["notes"] == 0
        and reading["annotations"] == 0
        and documents_added == 0
        and all(value == 0 for value in generated.values())
        and experiments["touched"] == 0
    )
    return {
        "days": days,
        "since": _short_date(since),
        "until": _short_date(now),
        "reading": reading,
        "documents_added": documents_added,
        "generated": generated,
        "experiments": experiments,
        "empty": empty,
        "text": text,
        "note": WEEKLY_NOTE,
    }
