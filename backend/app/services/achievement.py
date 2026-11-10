"""成果展示与 PPT 的服务层（菜单 #11「成果展示与 PPT」）。

## 设计前提：这是策展表，不是聚合视图

成果看板不自动拼「所有论文 + 所有实验」，而是让用户手动把某项产出**提名**为一条成果，
自己写展示措辞、排顺序、决定进不进 PPT。理由：不是所有实验都值得进组会 PPT，
这个筛选必须由人做。

## PPT 导出的两个诚实地雷点

1. **库没装就明说**：`python-pptx` 未安装时 `/ppt/availability` 返回 `available=false`
   并给出安装命令，绝不返回一个空 PPT 假装修好了。
2. **没有成果就不生成**：一条成果都没有时导出会被拒绝（400），
   而不是产出一个只有封面的空文件让人误以为导成功了。

## 为什么导出用 HTML 之外还要真 PPTX

学长的原话要「导出 PPT」。生成 .pptx 而不是让用户截图贴到 PPT 里，
是因为组会汇报时表格和文字需要可编辑。
"""

from __future__ import annotations

import io
import logging
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.research import Achievement, AchievementKind
from app.models.user import User, UserRole
from app.schemas.achievement import (
    AchievementBoard,
    AchievementCreateRequest,
    AchievementGroup,
    AchievementUpdateRequest,
    PptExportAvailability,
    PptExportRequest,
)

logger = logging.getLogger(__name__)

KIND_LABELS: dict[str, str] = {
    AchievementKind.paper.value: "论文",
    AchievementKind.experiment.value: "实验",
    AchievementKind.figure.value: "图表",
    AchievementKind.dataset.value: "数据集",
    AchievementKind.code.value: "代码 / 工具",
    AchievementKind.patent.value: "专利",
    AchievementKind.other.value: "其他",
}

# 看板展示顺序（论文在前，符合汇报习惯）
KIND_ORDER: tuple[AchievementKind, ...] = (
    AchievementKind.paper,
    AchievementKind.experiment,
    AchievementKind.figure,
    AchievementKind.dataset,
    AchievementKind.code,
    AchievementKind.patent,
    AchievementKind.other,
)


def _is_admin(user: User) -> bool:
    return user.role == UserRole.admin


def pptx_available() -> tuple[bool, str]:
    """检测 python-pptx 是否可用。返回 (是否可用, 缺失原因)。"""
    try:
        import pptx  # noqa: F401
    except ImportError:
        return False, "未安装 python-pptx，无法生成 .pptx 文件"
    return True, ""


# --------------------------------------------------------------------------
# 权限
# --------------------------------------------------------------------------


def get_owned_achievement(
    db: Session, achievement_id: uuid.UUID, user: User
) -> Achievement:
    item = db.get(Achievement, achievement_id)
    if item is None:
        raise ApiError(404, "ACHIEVEMENT_NOT_FOUND", "成果不存在")
    if item.owner_id != user.id and not _is_admin(user):
        raise ApiError(404, "ACHIEVEMENT_NOT_FOUND", "成果不存在")
    return item


# --------------------------------------------------------------------------
# CRUD
# --------------------------------------------------------------------------


def _next_display_order(db: Session, owner_id: uuid.UUID) -> int:
    """新成果默认排最后，避免用户没设顺序时全挤在 0 位上顺序随机。"""
    current = db.scalar(
        select(func.max(Achievement.display_order)).where(
            Achievement.owner_id == owner_id
        )
    )
    return (current or 0) + 10


def create_achievement(
    db: Session, user: User, payload: AchievementCreateRequest
) -> Achievement:
    data = payload.model_dump()
    if data.get("display_order") in (None, 0):
        data["display_order"] = _next_display_order(db, user.id)
    # Highlight 模型转成纯 dict 存 JSON
    data["highlights"] = [
        h if isinstance(h, dict) else h.model_dump() for h in payload.highlights
    ]
    data["kind"] = (
        payload.kind.value if isinstance(payload.kind, AchievementKind) else payload.kind
    )
    item = Achievement(owner_id=user.id, **data)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def update_achievement(
    db: Session, item: Achievement, payload: AchievementUpdateRequest
) -> Achievement:
    data = payload.model_dump(exclude_unset=True)
    if "highlights" in data and data["highlights"] is not None:
        data["highlights"] = [
            h if isinstance(h, dict) else h.model_dump() for h in payload.highlights
        ]
    if "kind" in data and data["kind"] is not None:
        kind = data["kind"]
        data["kind"] = kind.value if isinstance(kind, AchievementKind) else kind
    for field, value in data.items():
        setattr(item, field, value)
    db.commit()
    db.refresh(item)
    return item


def delete_achievement(db: Session, item: Achievement) -> None:
    db.delete(item)
    db.commit()


def reorder(db: Session, user: User, ordered_ids: list[uuid.UUID]) -> int:
    """按给定顺序重排。只改属于该用户的记录，忽略其他 id。"""
    if not ordered_ids:
        return 0
    stmt = select(Achievement).where(
        Achievement.id.in_(ordered_ids), Achievement.owner_id == user.id
    )
    items = {item.id: item for item in db.scalars(stmt).all()}
    changed = 0
    for index, aid in enumerate(ordered_ids):
        item = items.get(aid)
        if item is None:
            continue
        item.display_order = (index + 1) * 10
        changed += 1
    db.commit()
    return changed


# --------------------------------------------------------------------------
# 查询
# --------------------------------------------------------------------------


def list_achievements(
    db: Session,
    user: User,
    *,
    kind: AchievementKind | None = None,
    include_in_ppt: bool | None = None,
) -> list[Achievement]:
    stmt = select(Achievement)
    if not _is_admin(user):
        stmt = stmt.where(Achievement.owner_id == user.id)
    if kind is not None:
        stmt = stmt.where(Achievement.kind == kind.value)
    if include_in_ppt is not None:
        stmt = stmt.where(Achievement.include_in_ppt.is_(include_in_ppt))
    stmt = stmt.order_by(Achievement.display_order.asc(), Achievement.created_at.asc())
    return list(db.scalars(stmt).all())


def build_board(db: Session, user: User) -> AchievementBoard:
    """组看板数据：按类型分组，空类型也列出来提示去添加。"""
    from app.schemas.achievement import AchievementPublic

    items = list_achievements(db, user)
    buckets: dict[str, list[Achievement]] = {}
    for item in items:
        buckets.setdefault(item.kind, []).append(item)

    groups: list[AchievementGroup] = []
    empty: list[dict[str, str]] = []
    for kind in KIND_ORDER:
        bucket = buckets.get(kind.value, [])
        if not bucket:
            empty.append({"kind": kind.value, "label": KIND_LABELS[kind.value]})
            continue
        groups.append(
            AchievementGroup(
                kind=kind,
                label=KIND_LABELS[kind.value],
                count=len(bucket),
                items=[_to_public(item) for item in bucket],
            )
        )

    return AchievementBoard(
        total=len(items),
        ppt_count=sum(1 for i in items if i.include_in_ppt),
        groups=groups,
        empty_kinds=empty,
    )


def _to_public(item: Achievement) -> Any:
    from app.schemas.achievement import AchievementPublic

    data = AchievementPublic.model_validate(item)
    data.kind_label = KIND_LABELS.get(item.kind, item.kind)
    linked = any(
        [item.document_id, item.paper_draft_id, item.experiment_record_id]
    )
    data.source_kind = "linked" if linked else "manual"
    return data


def to_public(item: Achievement) -> Any:
    """对外暴露的转换（接口层用）。"""
    return _to_public(item)


# --------------------------------------------------------------------------
# PPT 导出
# --------------------------------------------------------------------------


def export_availability(
    db: Session, user: User, only_include_in_ppt: bool = True
) -> PptExportAvailability:
    """导出前的自检：库装了没、有多少条可导。"""
    available, reason = pptx_available()
    items = list_achievements(
        db, user, include_in_ppt=True if only_include_in_ppt else None
    )
    return PptExportAvailability(
        available=available,
        reason=reason,
        how_to_fix=(
            "" if available else "在 backend 目录执行：pip install \"python-pptx>=1.0,<2.0\""
        ),
        candidate_count=len(items),
    )


def _pick_items(
    db: Session, user: User, payload: PptExportRequest
) -> list[Achievement]:
    items = list_achievements(
        db, user, include_in_ppt=True if payload.only_include_in_ppt else None
    )
    if payload.kinds:
        allowed = {k.value if isinstance(k, AchievementKind) else k for k in payload.kinds}
        items = [i for i in items if i.kind in allowed]
    return items


def build_pptx(
    db: Session, user: User, payload: PptExportRequest
) -> tuple[bytes, str]:
    """生成组会 PPT，返回 (字节流, 文件名)。

    结构：封面（标题/副标题/日期）→ 每类成果一个分隔页 → 每条成果一页
    （标题 + 说明 + 关键数据表格）。没有成果时拒绝导出，不给空文件。
    """
    available, reason = pptx_available()
    if not available:
        raise ApiError(
            503,
            "PPTX_NOT_INSTALLED",
            reason,
            {"how_to_fix": 'pip install "python-pptx>=1.0,<2.0"'},
        )

    items = _pick_items(db, user, payload)
    if not items:
        raise ApiError(
            400,
            "NO_ACHIEVEMENT_TO_EXPORT",
            "没有可导出的成果。请先在成果看板里添加，或取消「只导出标记进 PPT 的」限制。",
            {"total_achievements": len(list_achievements(db, user))},
        )

    from datetime import datetime

    from pptx import Presentation
    from pptx.util import Inches, Pt

    prs = Presentation()
    prs.slide_width = Inches(13.333)  # 16:9
    prs.slide_height = Inches(7.5)

    # ---- 封面 ----
    cover = prs.slides.add_slide(prs.slide_layouts[0])
    cover.shapes.title.text = payload.title
    subtitle_placeholder = cover.placeholders[1]
    subtitle_parts = []
    if payload.subtitle:
        subtitle_parts.append(payload.subtitle)
    subtitle_parts.append(f"{len(items)} 项成果")
    subtitle_parts.append(datetime.now().strftime("%Y-%m-%d"))
    subtitle_placeholder.text = " · ".join(subtitle_parts)

    # ---- 按类型分组，每类先来一个分隔页 ----
    grouped: dict[str, list[Achievement]] = {}
    for item in items:
        grouped.setdefault(item.kind, []).append(item)

    for kind in KIND_ORDER:
        bucket = grouped.get(kind.value, [])
        if not bucket:
            continue

        # 分隔页
        section = prs.slides.add_slide(prs.slide_layouts[2])  # Section Header
        section.shapes.title.text = KIND_LABELS[kind.value]
        try:
            section.placeholders[1].text = f"共 {len(bucket)} 项"
        except (IndexError, KeyError):
            pass

        for item in bucket:
            slide = prs.slides.add_slide(prs.slide_layouts[1])  # Title and Content
            slide.shapes.title.text = item.title

            body = slide.placeholders[1]
            text_frame = body.text_frame
            text_frame.clear()

            first = True
            if item.description:
                para = text_frame.paragraphs[0]
                para.text = item.description
                para.level = 0
                first = False

            highlights = item.highlights or []
            if highlights:
                for h in highlights:
                    label = h.get("label", "")
                    value = h.get("value", "")
                    source = h.get("source")
                    line = f"{label}：{value}"
                    if source:
                        line += f"（来源：{source}）"
                    if first:
                        para = text_frame.paragraphs[0]
                        para.text = line
                        first = False
                    else:
                        para = text_frame.add_paragraph()
                        para.text = line
                    para.level = 1
                    para.font.size = Pt(18)

            if first:
                text_frame.paragraphs[0].text = "（暂无说明与数据点）"

    buffer = io.BytesIO()
    prs.save(buffer)
    buffer.seek(0)

    safe_title = "".join(
        ch for ch in payload.title if ch not in '\\/:*?"<>|'
    ).strip() or "成果汇报"
    filename = f"{safe_title}_{datetime.now().strftime('%Y%m%d')}.pptx"
    logger.info("导出 PPT：用户 %s，%d 条成果", user.id, len(items))
    return buffer.getvalue(), filename
