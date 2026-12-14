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

需求方的原话要「导出 PPT」。生成 .pptx 而不是让用户截图贴到 PPT 里，
是因为组会汇报时表格和文字需要可编辑。
"""

from __future__ import annotations

import io
import logging
import uuid
from contextvars import ContextVar
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.research import Achievement, AchievementKind
from app.models.user import User, UserRole
from app.services.ppt_theme import ACADEMIC_BLUE, Theme, resolve as resolve_theme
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
    """取一条成果并校验归属（**写**路径：只能动自己的）。

    增删改与「提名进 PPT」都走它；admin 要看别人的成果列表走 `list_achievements`，
    不要为了「让 admin 也能打开详情」在这里放开 —— 那会连带放开删改。
    """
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
    project_id: uuid.UUID | None = None,
    uncategorized: bool = False,
) -> list[Achievement]:
    stmt = select(Achievement)
    if not _is_admin(user):
        stmt = stmt.where(Achievement.owner_id == user.id)
    if kind is not None:
        stmt = stmt.where(Achievement.kind == kind.value)
    if include_in_ppt is not None:
        stmt = stmt.where(Achievement.include_in_ppt.is_(include_in_ppt))

    # 课题过滤（三态）。成果列表不分页，所以只有一处要加。
    from app.services import project_scope

    pid, only_unc = project_scope.resolve_project_scope(
        project_id=project_id, uncategorized=uncategorized
    )
    if pid is not None:
        stmt = stmt.where(Achievement.project_id == pid)
    elif only_unc:
        stmt = stmt.where(Achievement.project_id.is_(None))
    stmt = stmt.order_by(Achievement.display_order.asc(), Achievement.created_at.asc())
    return list(db.scalars(stmt).all())


def build_board(
    db: Session,
    user: User,
    *,
    project_id: uuid.UUID | None = None,
    uncategorized: bool = False,
) -> AchievementBoard:
    """组看板数据：按类型分组，空类型也列出来提示去添加。

    课题过滤三态见 `services/project_scope` —— 必须传下去，
    否则看板永远是全部成果，切课题时这页不动。
    """
    from app.schemas.achievement import AchievementPublic

    items = list_achievements(
        db, user, project_id=project_id, uncategorized=uncategorized
    )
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


# ---------------------------------------------------------------------------
# PPT 版式常量
#
# 之前直接用 python-pptx 默认模板的 layout 0/1/2（白底黑字 + Calibri +
# 项目符号列表），导出来像 2003 年的幻灯片；更要紧的是**图表类成果的
# figure_key 完全没被用上，7 页 PPT 里一张图都没有**——那才是这类成果的
# 主体内容。这里改成自己画：空白版式 + 统一配色 + 有图就嵌图。
# ---------------------------------------------------------------------------

_W, _H = 13.333, 7.5            # 16:9
_FONT = "微软雅黑"

#: 当前这次导出的主题（B5-29）。
#:
#: ## 为什么用 ContextVar 而不是给每个渲染函数加 `theme` 参数
#:
#: 有 8 个渲染函数、60 处取色点（`_t().ink` / `_t().primary` …）。加参数意味着
#: **每一个调用点都要传**，包括 `_add_para` 这种被调 40 次的基础函数；
#: 而漏传一处不会报错，只会让那一处固定用默认色 —— 深色主题下表现为
#: 「某一行字是黑的，看不见」。
#:
#: ContextVar 的作用域是「一次请求」，天然支持并发：两个用户同时导出
#: 不同主题的 PPT 不会互相串。这也是不用模块级全局变量的理由 ——
#: uvicorn 虽然默认单进程，但协程之间会交错。
_THEME: ContextVar[Theme] = ContextVar("ppt_theme", default=ACADEMIC_BLUE)


def _t() -> Theme:
    """当前主题的简写。渲染函数里大量出现，名字短一点读起来不吵。"""
    return _THEME.get()


def _set_theme(theme: Theme) -> None:
    """设定本次导出的主题。

    单独一个函数而不是让调用方直接 `.set()`：`ppt_outline` 也要用，
    而 `_THEME` 是模块私有的 —— 让它 import 一个下划线变量虽然可行，
    但会让「两个模块共享同一份状态」这件事变得不明显。
    这里留一个显式入口，读代码时一眼能看到改主题只有一个地方。
    """
    _THEME.set(theme)


def current_theme() -> Theme:
    """读取当前主题（公开版，供接口层写审计/前端回显）。"""
    return _THEME.get()


def _apply_font(run, size: float, bold: bool, color: str, name: str = _FONT) -> None:
    """给 run 设字号/字重/颜色，并把中文字体也指到 name。

    只设 `font.name` 只改 a:latin（西文），中文会退回主题默认字体（宋体），
    中英混排时两种字形明显不搭。中文字体在 a:ea 里，必须显式写。
    """
    from pptx.oxml.ns import qn
    from pptx.util import Pt

    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = name
    from pptx.dml.color import RGBColor

    run.font.color.rgb = RGBColor.from_string(color)

    rPr = run._r.get_or_add_rPr()
    ea = rPr.find(qn("a:ea"))
    if ea is None:
        ea = rPr.makeelement(qn("a:ea"), {"typeface": name})
        latin = rPr.find(qn("a:latin"))
        # a:ea 必须排在 a:latin 之后，否则 PowerPoint 打开会提示修复
        if latin is not None:
            latin.addnext(ea)
        else:
            rPr.append(ea)
    else:
        ea.set("typeface", name)


def _clip_text(text: str, limit: int) -> str:
    """超长截断，并把截断处残留的标点一并去掉。

    直接 `text[:n] + "…"` 会切出「……可回溯到原文片段\n。」这种
    句号单独占一行的效果，看着像排版出错。
    """
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    clipped = text[: limit - 1].rstrip()
    while clipped and clipped[-1] in "，,。.；;：:、）)】」”\"'":
        clipped = clipped[:-1].rstrip()
    return clipped + "…"


def _add_para(
    tf,
    text: str,
    *,
    size: float = 14,
    bold: bool = False,
    color: str = _t().ink,
    first: bool = False,
    space_after: float = 0,
    space_before: float = 0,
    line: float = 1.35,
    align=None,
):
    from pptx.util import Pt

    para = tf.paragraphs[0] if first else tf.add_paragraph()
    para.text = ""
    run = para.add_run()
    run.text = text
    _apply_font(run, size, bold, color)
    para.line_spacing = line
    para.space_after = Pt(space_after)
    para.space_before = Pt(space_before)
    if align is not None:
        para.alignment = align
    return para


def _textbox(slide, x: float, y: float, w: float, h: float, *, anchor=None):
    from pptx.util import Inches

    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = 0
    tf.margin_top = tf.margin_bottom = 0
    if anchor is not None:
        tf.vertical_anchor = anchor
    return tb, tf


def _rect(slide, x, y, w, h, color: str, *, radius: bool = False):
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches

    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    shp = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
    shp.fill.solid()
    shp.fill.fore_color.rgb = RGBColor.from_string(color)
    shp.line.fill.background()
    # 默认形状带阴影，投影在浅底上显得脏
    shp.shadow.inherit = False
    if radius:
        # 圆角半径按高度比例，避免小方块被切成胶囊
        try:
            shp.adjustments[0] = 0.08
        except (IndexError, ValueError):
            pass
    return shp


def _blank_slide(prs):
    """建一张空白版式的新页，并按主题铺底色。

    ## 为什么要铺底色

    深色主题只改文字颜色是不够的：PPT 默认白底 + 浅色文字 = 一片白，
    什么都看不见。底色必须是**形状**而不是版式背景色 ——
    `python-pptx` 没有直接设「幻灯片背景色」的公开 API，
    用 `background.fill` 在部分版本上不生效，而铺一个满页矩形稳定可靠。

    ## 为什么要把形状挪到最底层

    `add_shape` 是 append 到 spTree 末尾的，也就是**盖在所有已存在内容之上**。
    在空页上先铺底色没问题，但如果后续代码先加了文字再加底色，
    底色就会把文字盖掉。这里显式挪到 index 2（spTree 前两个是
    nvGrpSpPr / grpSpPr，属结构性节点），保证它永远在最底。
    """
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    theme = _t()
    if theme.background:
        bg = _rect(slide, 0, 0, _W, _H, theme.background)
        sp_tree = slide.shapes._spTree
        sp_tree.remove(bg._element)
        sp_tree.insert(2, bg._element)
    return slide


def _footer(slide, page: int, total: int) -> None:
    from pptx.enum.text import PP_ALIGN

    _rect(slide, 0.75, 6.92, _W - 1.5, 0.01, _t().line)
    _, tf = _textbox(slide, 0.75, 7.0, 8.0, 0.28)
    _add_para(tf, "科研辅助 Agent · 成果汇报", size=9.5, color=_t().faint, first=True)
    _, tf2 = _textbox(slide, _W - 2.0, 7.0, 1.25, 0.28)
    _add_para(
        tf2, f"{page} / {total}", size=9.5, color=_t().faint, first=True, align=PP_ALIGN.RIGHT
    )


def _cover(prs, payload: PptExportRequest, count: int) -> None:
    """封面：左侧竖色带 + 大标题 + 副标题 + 日期。"""
    from datetime import datetime

    from pptx.enum.text import PP_ALIGN

    slide = _blank_slide(prs)

    # 左侧色带
    _rect(slide, 0, 0, 0.28, _H, _t().primary)

    _, tf = _textbox(slide, 1.15, 2.05, 10.6, 1.5)
    _add_para(tf, payload.title, size=42, bold=True, color=_t().ink, first=True, line=1.2)

    if payload.subtitle:
        _, tfs = _textbox(slide, 1.15, 3.35, 10.6, 0.6)
        _add_para(tfs, payload.subtitle, size=17, color=_t().muted, first=True)

    # 一条短横线，替代默认模板那条花哨装饰
    _rect(slide, 1.15, 4.5, 1.1, 0.045, _t().primary)

    _, tfm = _textbox(slide, 1.15, 4.85, 10.6, 0.4)
    meta = f"{count} 项成果　·　{datetime.now().strftime('%Y-%m-%d')}"
    _add_para(tfm, meta, size=14, color=_t().faint, first=True)


def _kind_badge(slide, kind: str) -> None:
    """成果类型做成小色块标签，替代原来那整页的分隔页。"""
    label = KIND_LABELS.get(kind, kind)
    _rect(slide, 0.75, 0.52, 0.86, 0.28, _t().primary_soft, radius=True)
    _, tf = _textbox(slide, 0.75, 0.52, 0.86, 0.28, anchor=1)  # 1 = MIDDLE
    from pptx.enum.text import PP_ALIGN

    _add_para(tf, label, size=10.5, bold=True, color=_t().primary, first=True, align=PP_ALIGN.CENTER)


def _figure_path(figure_key: str | None):
    """把 figure_key 解析成磁盘路径；拿不到就返回 None（不阻断导出）。"""
    if not figure_key:
        return None
    from app.services import storage

    try:
        path = storage.resolve(figure_key)
    except Exception:  # noqa: BLE001 - 非法键不该让整个导出失败
        return None
    return path if path.is_file() else None


def _crop_white(path):
    """裁掉图片四周的纯白边，返回 (BytesIO 或 None, 宽, 高)。

    为什么要裁：生成的科研图四周留了大片白底（画布 900x520，内容只占中间
    约 80%），直接等比塞进 PPT 的图片框后，图看起来比实际小一圈，
    右侧文字区被迫压缩。裁掉白边能多出约 15% 的有效画面。

    只裁「整行/整列都接近纯白」的部分，不碰任何有内容的像素。
    """
    from PIL import Image, ImageChops

    try:
        im = Image.open(path)
    except Exception:  # noqa: BLE001
        return None, 0, 0

    try:
        im = im.convert("RGB")
        # 与纯白做差 → 非白区域的包围盒
        bg = Image.new("RGB", im.size, (255, 255, 255))
        diff = ImageChops.difference(im, bg)
        bbox = diff.getbbox()
        if not bbox:
            # 整张都是白的，没内容
            return None, 0, 0

        # 四周各留 6px 呼吸空间，免得把边框线裁掉一半
        pad = 6
        left = max(0, bbox[0] - pad)
        top = max(0, bbox[1] - pad)
        right = min(im.width, bbox[2] + pad)
        bottom = min(im.height, bbox[3] + pad)

        cropped = im.crop((left, top, right, bottom))

        import io as _io

        buf = _io.BytesIO()
        cropped.save(buf, format="PNG", optimize=False)
        buf.seek(0)
        return buf, cropped.width, cropped.height
    except Exception:  # noqa: BLE001
        return None, 0, 0
    finally:
        try:
            im.close()
        except Exception:  # noqa: BLE001
            pass


def _fit_image(slide, path, x: float, y: float, w: float, h: float) -> bool:
    """把图片等比缩放进 (x, y, w, h) 框内并居中；失败返回 False。"""
    from pptx.util import Inches

    buf, iw, ih = _crop_white(path)
    if buf is not None and iw and ih:
        source = buf
    else:
        # 裁剪失败就退回原文件
        try:
            from PIL import Image

            with Image.open(path) as im:
                iw, ih = im.size
        except Exception:  # noqa: BLE001 - 图坏了就当没有，不能整个导出失败
            return False
        source = str(path)

    if not iw or not ih:
        return False

    scale = min(w / iw, h / ih)
    dw, dh = iw * scale, ih * scale
    left = x + (w - dw) / 2
    top = y + (h - dh) / 2
    try:
        slide.shapes.add_picture(source, Inches(left), Inches(top), Inches(dw), Inches(dh))
    except Exception:  # noqa: BLE001
        return False
    return True


def _highlights_block(
    slide,
    highlights,
    x: float,
    y: float,
    w: float,
    *,
    max_items: int = 5,
    bottom: float | None = None,
) -> float:
    """关键指标做成上下堆叠的小卡片，返回占用高度。

    `bottom` 给了就按可用高度均分卡片高度（上下限 0.72~1.15），
    否则固定 0.72。为什么要均分：只有 2 项指标时，右侧会空出小半页，
    看着像漏了两条；拉高卡片能把版面填实。
    """
    rows = [h for h in highlights if isinstance(h, dict)][:max_items]
    if not rows:
        return 0.0

    gap = 0.12
    if bottom is not None:
        avail = max(0.0, bottom - y)
        slot = (avail - gap * (len(rows) - 1)) / len(rows) if rows else 0
        slot = max(0.72, min(1.15, slot))
    else:
        slot = 0.72

    cursor = y
    for h in rows:
        label = str(h.get("label", "")).strip()
        value = str(h.get("value", "")).strip()
        source = str(h.get("source") or "").strip()

        _rect(slide, x, cursor, w, slot, _t().primary_soft, radius=True)
        # 左侧 3px 竖条：区分「数据」与普通文本块
        _rect(slide, x, cursor + 0.12, 0.035, slot - 0.24, _t().primary)

        # 标签与数值在卡内垂直居中：卡片被拉高时不会挤在顶部
        pad = (slot - 0.5) / 2
        _, tf = _textbox(slide, x + 0.2, cursor + pad, w - 0.35, 0.28)
        _add_para(tf, label, size=10.5, color=_t().muted, first=True)

        _, tfv = _textbox(slide, x + 0.2, cursor + pad + 0.24, w - 0.35, 0.32)
        line = value
        if source:
            line += f"　（{source}）"
        _add_para(tfv, line, size=15, bold=True, color=_t().ink, first=True)

        cursor += slot + gap
    return cursor - gap - y


def _item_slide(prs, item, page: int, total: int) -> None:
    """一条成果一页。有 figure_key 且文件在 → 左图右文；否则整页文字。"""
    from pptx.enum.text import PP_ALIGN

    slide = _blank_slide(prs)
    _kind_badge(slide, item.kind)

    # 标题（限定两行高度，过长自动截断靠 word_wrap）
    _, tft = _textbox(slide, 1.75, 0.44, _W - 2.5, 0.8)
    title = item.title if len(item.title) <= 46 else item.title[:45] + "…"
    _add_para(tft, title, size=23, bold=True, color=_t().ink, first=True, line=1.25)

    _rect(slide, 0.75, 1.42, _W - 1.5, 0.012, _t().line)

    fig = _figure_path(getattr(item, "figure_key", None))
    embedded = False
    pic_top, pic_bottom = 1.72, 6.6

    if fig is not None:
        # 框按 1.73 比例（900x520 的图）收紧：给 7.2 宽，高 4.16，
        # 垂直居中后上下各只留 0.22，几乎不留白
        embedded = _fit_image(slide, fig, 0.72, 1.72, 7.2, 4.16)
        if embedded:
            pic_top, pic_bottom = 1.72 + 0.22, 1.72 + 0.22 + 4.16

    if embedded:
        # 左图右文。文字块顶点与图片顶点对齐，不然会悬在图片上方 0.4 英寸。
        # 宽度给到 4.68：55 字的中文描述在 11.5pt 下约 2.2 行，
        # 再窄一点就会把句号挤到第三行（看着像排版出错）。
        tx, tw = 8.1, _W - 8.1 - 0.55
        ty = pic_top

        if item.description:
            _, tfd = _textbox(slide, tx, ty, tw, 1.5)
            desc = _clip_text(item.description, 150)
            _add_para(tfd, desc, size=11.5, color=_t().muted, first=True, line=1.5)
            # 描述占几行就下移几行，别固定 1.55 —— 两行文字时下面会空一截
            lines = 1 + len(desc) // 17
            ty += 0.28 * lines + 0.5

        # 右侧空间有多高就给多少个指标卡，最多 4 个：
        # 固定 3 个时只有 2 项数据的成果会让下半页空一大块。
        room = pic_bottom - ty
        allow = max(1, min(4, int(room // 0.84)))
        _highlights_block(
            slide, item.highlights or [], tx, ty, tw,
            max_items=allow, bottom=pic_bottom,
        )
    else:
        # 整页文字：说明在上，指标两列排
        ty = 1.75
        if item.description:
            _, tfd = _textbox(slide, 0.78, ty, _W - 1.55, 1.6)
            desc = _clip_text(item.description, 320)
            _add_para(tfd, desc, size=13.5, color=_t().muted, first=True, line=1.55)
            ty += 1.9

        rows = [h for h in (item.highlights or []) if isinstance(h, dict)][:6]
        if rows:
            col_w = (_W - 1.55 - 0.3) / 2
            for i, h in enumerate(rows):
                cx = 0.78 + (i % 2) * (col_w + 0.3)
                cy = ty + (i // 2) * 0.92
                label = str(h.get("label", "")).strip()
                value = str(h.get("value", "")).strip()
                source = str(h.get("source") or "").strip()

                _rect(slide, cx, cy, col_w, 0.78, _t().primary_soft, radius=True)
                _rect(slide, cx, cy + 0.13, 0.035, 0.52, _t().primary)
                _, tfl = _textbox(slide, cx + 0.22, cy + 0.11, col_w - 0.4, 0.28)
                _add_para(tfl, label, size=11, color=_t().muted, first=True)
                _, tfv = _textbox(slide, cx + 0.22, cy + 0.37, col_w - 0.4, 0.32)
                line = value + (f"　（{source}）" if source else "")
                _add_para(tfv, line, size=15, bold=True, color=_t().ink, first=True)

        if not item.description and not rows:
            _, tfe = _textbox(slide, 0.78, ty, _W - 1.55, 0.5)
            _add_para(tfe, "（暂无说明与数据点）", size=12, color=_t().faint, first=True)

    _footer(slide, page, total)


def build_pptx(
    db: Session, user: User, payload: PptExportRequest, *, theme_id: str | None = None
) -> tuple[bytes, str]:
    """生成组会 PPT，返回 (字节流, 文件名)。

    结构：封面 → 每条成果一页（有图的左图右文，无图的整页文字）。
    没有成果时拒绝导出，不给空文件。

    与上一版的差别：
    - 去掉「每类成果一个分隔页」——3 项成果会变成 7 页，页多内容少
    - 不再用默认模板的 layout 0/1/2，改成空白版式自己排版
    - **图表类成果的 figure_key 现在会真的嵌进 PPT**（原来完全没用上）
    """
    available, reason = pptx_available()
    if not available:
        raise ApiError(
            503,
            "PPTX_NOT_INSTALLED",
            reason,
            {"how_to_fix": 'pip install "python-pptx>=1.0,<2.0"'},
        )

    # 主题要**在第一个 slide 创建之前**设好：封面就是在 `_cover` 里画的，
    # 晚一步会让封面用默认配色、正文用新主题，同一份文件里两套颜色。
    _THEME.set(resolve_theme(theme_id))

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
    from pptx.util import Inches

    prs = Presentation()
    prs.slide_width = Inches(_W)
    prs.slide_height = Inches(_H)

    _cover(prs, payload, len(items))

    grouped: dict[str, list[Achievement]] = {}
    for item in items:
        grouped.setdefault(item.kind, []).append(item)

    total = 1 + len(items)
    page = 1
    embedded_count = 0
    for kind in KIND_ORDER:
        for item in grouped.get(kind.value, []):
            page += 1
            _item_slide(prs, item, page, total)
            if _figure_path(getattr(item, "figure_key", None)) is not None:
                embedded_count += 1

    buffer = io.BytesIO()
    prs.save(buffer)
    buffer.seek(0)

    safe_title = "".join(
        ch for ch in payload.title if ch not in '\\/:*?"<>|'
    ).strip() or "成果汇报"
    filename = f"{safe_title}_{datetime.now().strftime('%Y%m%d')}.pptx"
    logger.info(
        "导出 PPT：用户 %s，%d 条成果，%d 张图内嵌", user.id, len(items), embedded_count
    )
    return buffer.getvalue(), filename
