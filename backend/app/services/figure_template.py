"""图样式模板服务（D2）。

权限口径：模板是**纯私人**的（与文献笔记一致，见 `services/notes.py` 的文件头）。
理由：样式模板是「我投这本刊时调出来的参数」，不是公共资产；
同门之间要共享，应当走「导出 / 导入 JSON」，而不是让所有人的下拉都变长。
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.figure_template import FigureTemplate
from app.models.user import User
from app.schemas.figure_template import FigureStylePayload

logger = logging.getLogger(__name__)

#: 单个用户最多存几套。
#:
#: 12 与前端 localStorage 版的上限（`CUSTOM_STYLE_LIMIT`）一致 ——
#: 迁移过来时不会因为「服务端上限比本地小」而丢几条。
#: 上限存在的理由不是省空间（一条不到 1KB），而是**下拉列表的可读性**：
#: 超过十几条之后，「套用样式」变成选择题，而真实差异通常只有几套。
MAX_TEMPLATES = 12


def _as_json(style: FigureStylePayload) -> dict[str, object]:
    """转成落库的 JSON。

    用 snake_case（后端命名）而不是直接 `model_dump()` 之后保留 camelCase：
    库里存的名字要与 `schemas/figure_template.py::from_row` 的读法一致，
    两边任一处改名会让另一边读到默认值 —— **而默认值不会报错**。
    """
    return {
        "title_size": style.title_size,
        "axis_font_size": style.axis_font_size,
        "palette_index": style.palette_index,
        "legend_pos": style.legend_pos,
        "show_label": style.show_label,
        "show_grid_x": style.show_grid_x,
        "show_grid_y": style.show_grid_y,
        "bar_width": style.bar_width,
        "line_width": style.line_width,
        "smooth": style.smooth,
        "area": style.area,
        "ratio": style.ratio,
    }


def list_templates(db: Session, *, user: User) -> list[FigureTemplate]:
    """我的全部模板，最近改过的排前面。

    **不按名字排**：用户刚调完的那套最可能马上用，按 `updated_at` 倒序
    比按拼音排更贴近真实使用顺序。名字排序在「找某一套」时才更好，
    而那种场景下拉里已经能打字过滤。
    """
    return list(
        db.scalars(
            select(FigureTemplate)
            .where(FigureTemplate.owner_id == user.id)
            .order_by(FigureTemplate.updated_at.desc())
        ).all()
    )


def _get_owned(db: Session, *, user: User, template_id: uuid.UUID) -> FigureTemplate:
    """取一条并校验归属。越权按 404（与 `notes.get_note` 同一口径：
    不暴露「这条存在」）。"""
    row = db.get(FigureTemplate, template_id)
    if row is None or row.owner_id != user.id:
        raise ApiError(404, "TEMPLATE_NOT_FOUND", "样式模板不存在")
    return row


def create_template(
    db: Session,
    *,
    user: User,
    name: str,
    style: FigureStylePayload,
) -> FigureTemplate:
    """新建。**重名则覆盖**。

    ## 为什么覆盖而不是 409

    用户的真实意图是「把我这套存成期刊 A」。他已经有「期刊 A」时，
    正确响应是更新它 —— 弹一个「已存在」让他先删再存，是让他多做两步
    才能完成本来就想做的事。

    与前端 localStorage 版的 `upsertCustomStyle` 行为一致，
    迁移前后用户感受不到差别（只是不再换浏览器就丢）。

    ## 覆盖时不重置 `created_at`

    「这套样式是什么时候开始调的」有信息量（能看出调了多少轮）。
    `updated_at` 由 `onupdate` 自动推进，那才是排序依据。
    """
    trimmed = name.strip()
    if trimmed == "":
        raise ApiError(422, "TEMPLATE_NAME_EMPTY", "模板名不能为空")

    existing = db.scalar(
        select(FigureTemplate).where(
            FigureTemplate.owner_id == user.id,
            FigureTemplate.name == trimmed,
        )
    )
    if existing is not None:
        existing.style = _as_json(style)
        db.commit()
        db.refresh(existing)
        logger.info("覆盖图样式模板 id=%s name=%s", existing.id, trimmed)
        return existing

    total = db.scalar(
        select(func.count())
        .select_from(FigureTemplate)
        .where(FigureTemplate.owner_id == user.id)
    ) or 0
    if total >= MAX_TEMPLATES:
        # 明确报错而不是静默丢弃最新的一条：用户点「保存」却什么都没发生，
        # 比「提示存不下了」更让人困惑（与前端 `saveCustomStyles` 返回 false 同一口径）
        raise ApiError(
            409,
            "TEMPLATE_LIMIT",
            f"最多存 {MAX_TEMPLATES} 套样式，请先删掉不用的",
        )

    row = FigureTemplate(owner_id=user.id, name=trimmed, style=_as_json(style))
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info("新建图样式模板 id=%s name=%s", row.id, trimmed)
    return row


def update_template(
    db: Session,
    *,
    user: User,
    template_id: uuid.UUID,
    name: str | None = None,
    style: FigureStylePayload | None = None,
) -> FigureTemplate:
    """改名 / 改样式。两项都可选，只传一项就只改一项。

    ## 改名撞了别人的名字怎么办

    改成一个**自己另一套**已经占用的名字 → 409。这里不能像 `create` 那样
    「重名则覆盖」：那会静默删掉另一套样式，而用户此刻的意图是「改这个的名字」，
    不是「合并两条」。
    """
    row = _get_owned(db, user=user, template_id=template_id)

    if name is not None:
        trimmed = name.strip()
        if trimmed == "":
            raise ApiError(422, "TEMPLATE_NAME_EMPTY", "模板名不能为空")
        if trimmed != row.name:
            clash = db.scalar(
                select(FigureTemplate).where(
                    FigureTemplate.owner_id == user.id,
                    FigureTemplate.name == trimmed,
                    FigureTemplate.id != row.id,
                )
            )
            if clash is not None:
                raise ApiError(
                    409,
                    "TEMPLATE_NAME_TAKEN",
                    f"已经有一套叫「{trimmed}」的样式了，换个名字",
                )
            row.name = trimmed

    if style is not None:
        row.style = _as_json(style)

    db.commit()
    db.refresh(row)
    return row


def delete_template(db: Session, *, user: User, template_id: uuid.UUID) -> None:
    row = _get_owned(db, user=user, template_id=template_id)
    db.delete(row)
    db.commit()
    logger.info("删除图样式模板 id=%s", template_id)
