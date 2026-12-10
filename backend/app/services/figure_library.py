"""图库的服务层（B5-30）。

## 三条边界

**① 只看自己的图。** 图库是「我的」图库，不做团队共享。理由：图里可能带
未发表的数据，而本系统的可见性模型（文档有 `visibility`）没有覆盖到图这一层。
真要做共享，得先设计「图属于谁、被谁引用」这套关系 —— 那是引用计数，
也就是计划表明确说「别一上来就做」的那件事。

**② 不自动删。** 见 `models/library_figure.py` 的 docstring。
这个模块只提供 `delete_figure`（用户手点才调），**没有任何按时间/按引用清理的函数**。

**③ 换图 = 新建，不是替换。** 没有 `replace_file`。理由：替换会让已经在用
这张图的地方（PPT 某一页、成果页「主要图表」）悄悄变样，而且是**下次打开才变**。
「再存一张」虽然多一条记录，但不会改别人的引用。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.library_figure import FigureSource, LibraryFigure
from app.models.user import User
from app.services import storage

logger = logging.getLogger(__name__)

#: 单图上限。
#:
#: 600dpi 双栏（4205×2365）的 PNG 约 3–4MB，留一倍余量。**不能设更大**：
#: 图库是长期积累的地方，一条 20MB 的记录会让备份、迁移、`pg_dump` 都变重，
#: 而且超过这个尺寸的图在 Word 里插入本身就会卡。
MAX_BYTES = 8 * 1024 * 1024

#: 允许存进来的 MIME。**只收 PNG**：
#: - SVG 存进来后前端要显示缩略图，而 `<img src=".svg">` 是**脚本执行面**
#:   （SVG 里可以带 `<script>`），我们不做消毒就不该收；
#: - JPEG 是有损格式，学术配图不该用，收了只会让人以为系统推荐它。
ALLOWED_TYPES = {"image/png"}

#: 分页上限。图库是网格展示，一页 60 张已经要看很久了。
MAX_PAGE_SIZE = 60


def _width_mm(width: int | None, dpi: int | None) -> int | None:
    """像素宽 + dpi → 毫米宽（取整）。

    `dpi` 缺失或为 0 时返回 `None` 而不是 0 —— 0mm 宽的图在界面上会显示成
    「0×0mm」，比「未知」更容易被当成 bug。
    """
    if width is None or dpi is None or dpi <= 0 or width <= 0:
        return None
    return round(width / dpi * 25.4)


def create_figure(
    db: Session,
    user: User,
    *,
    stream: BinaryIO,
    filename: str,
    content_type: str | None,
    title: str,
    source: str,
    chart_kind: str | None,
    width: int | None,
    height: int | None,
    dpi: int | None,
    note: str | None,
    project_id: uuid.UUID | None,
    source_id: uuid.UUID | None = None,
    chart_spec: dict[str, Any] | None = None,
) -> LibraryFigure:
    """把一张图存进图库。

    ## 为什么 MIME 与「是不是真 PNG」都要查

    `content_type` 是客户端说的，能随便填。只信它等于让「上传 HTML 却自称
    PNG」的请求通过 —— 而这个系统会把文件下发给别人看（PPT 导出、成果页）。
    所以再读前 8 个字节比对 PNG magic。做法与 `figures.stamp_png_dpi` 一致。

    ## 为什么 source 要校验

    `source` 会参与前端展示分组（图表 / 拼图 / 上传）。收到不认识的值时
    回落到 `upload` 而不是 422：这个字段是**我们自己前端传的**，
    它传错说明前端有 bug，但用户不该因此存不进图。
    """
    if content_type is not None and content_type not in ALLOWED_TYPES:
        raise ApiError(
            422,
            "UNSUPPORTED_FIGURE_TYPE",
            "图库只收 PNG。SVG 里可以带脚本，不收；JPEG 是有损格式，学术配图不该用",
        )

    safe_source = source if source in {
        FigureSource.chart,
        FigureSource.composite,
        FigureSource.upload,
        FigureSource.experiment,
    } else FigureSource.upload

    # D1：只有 experiment 来源才保留 source_id / chart_spec。
    # 别的来源即使传了也丢掉 —— 否则会留下「source=upload 但挂着实验 id」
    # 这种谁也解释不了的组合，而它会在重算入口里冒出来。
    if safe_source != FigureSource.experiment:
        source_id = None
        chart_spec = None

    stored = storage.save_stream(
        stream,
        filename=filename or "figure.png",
        owner_id=user.id,
        max_bytes=MAX_BYTES,
        prefix="figures",
    )

    # 落盘之后再验 magic：先验要先把整个流读进内存（8MB），
    # 而 `save_stream` 本来就是流式写盘 + 顺带算 sha256。
    # 验失败就把刚写的删掉 —— 留着一个非法文件比报错更糟。
    path = storage.resolve(stored.key)
    with path.open("rb") as handle:
        head = handle.read(8)
    if not head.startswith(b"\x89PNG\r\n\x1a\n"):
        storage.delete(stored.key)
        raise ApiError(
            422,
            "NOT_A_PNG",
            "文件头不是 PNG。图库只收 PNG（矢量请用绘图页的「导出 SVG」直接下载）",
        )

    figure = LibraryFigure(
        owner_id=user.id,
        title=(title or "未命名图").strip()[:200] or "未命名图",
        source=safe_source,
        source_id=source_id,
        chart_spec=chart_spec,
        chart_kind=(chart_kind or None) and chart_kind[:24],
        file_key=stored.key,
        filename=stored.name,
        size=stored.size,
        content_type="image/png",
        width=width if (width or 0) > 0 else None,
        height=height if (height or 0) > 0 else None,
        dpi=dpi if (dpi or 0) > 0 else None,
        width_mm=_width_mm(width, dpi),
        project_id=project_id,
        note=(note or None) and note[:500],
    )
    db.add(figure)
    db.commit()
    db.refresh(figure)
    logger.info(
        "图库新增：user=%s id=%s %sx%s dpi=%s %s 字节",
        user.id,
        figure.id,
        figure.width,
        figure.height,
        figure.dpi,
        figure.size,
    )
    return figure


def list_figures(
    db: Session,
    user: User,
    *,
    q: str | None = None,
    source: str | None = None,
    project_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[LibraryFigure], int]:
    """我的图，按创建时间倒序。

    `q` 只搜标题与备注：图库里没有正文可搜，而按图内容检索是另一件事
    （要么上向量、要么人工打标签），不在本项范围。
    """
    safe_page = max(1, page)
    safe_size = min(max(1, page_size), MAX_PAGE_SIZE)

    conditions = [LibraryFigure.owner_id == user.id]
    if q is not None and q.strip() != "":
        pattern = f"%{q.strip()}%"
        conditions.append(
            # 标题或备注任一命中。SQLite 的 LIKE 对中文可用（按 UTF-8 字节比较，
            # 子串语义正确），不需要额外的分词
            LibraryFigure.title.like(pattern) | LibraryFigure.note.like(pattern)
        )
    if source is not None and source.strip() != "":
        conditions.append(LibraryFigure.source == source.strip())
    if project_id is not None:
        conditions.append(LibraryFigure.project_id == project_id)

    total = db.scalar(select(func.count()).select_from(LibraryFigure).where(*conditions)) or 0
    rows = list(
        db.scalars(
            select(LibraryFigure)
            .where(*conditions)
            .order_by(LibraryFigure.created_at.desc(), LibraryFigure.id.desc())
            .offset((safe_page - 1) * safe_size)
            .limit(safe_size)
        )
    )
    return rows, total


def get_owned_figure(db: Session, figure_id: uuid.UUID, user: User) -> LibraryFigure:
    """取一条，不是自己的就 404。

    **用 404 不用 403**：403 等于告诉对方「这个 id 存在但不是你的」，
    在多用户环境里能用来枚举别人有哪些图。
    

    **写**：归属校验用（删除 / 改名 / 挪课题都走它），读用 `list_figures`。
    """
    figure = db.get(LibraryFigure, figure_id)
    if figure is None or figure.owner_id != user.id:
        raise ApiError(404, "FIGURE_NOT_FOUND", "这张图不存在，或不在你的图库里")
    return figure


def update_figure(
    db: Session,
    figure: LibraryFigure,
    *,
    title: str | None,
    note: str | None,
    project_id: uuid.UUID | None,
    project_id_set: bool,
) -> LibraryFigure:
    """改名 / 改备注 / 换课题。

    `project_id_set` 用来区分「没传这个字段」（保持原样）与「显式传 null」
    （移出课题）。Pydantic 的 `model_fields_set` 能给这个信息，
    但它只到 schema 层 —— 服务层收一个布尔更直白，也不用依赖 pydantic 内部。
    """
    if title is not None:
        cleaned = title.strip()[:200]
        if cleaned == "":
            raise ApiError(422, "EMPTY_FIGURE_TITLE", "标题不能为空。想改名字请给一个具体的名字")
        figure.title = cleaned
    if note is not None:
        figure.note = note.strip()[:500] or None
    if project_id_set:
        figure.project_id = project_id
    db.commit()
    db.refresh(figure)
    return figure


def delete_figure(db: Session, figure: LibraryFigure) -> None:
    """删除一条（**只能由用户手点触发**）。

    ## 为什么先删库再删文件

    反过来的风险更大：文件删了但 `db.commit()` 失败，就留下一条
    「点开 404」的幽灵记录 —— 用户会反复重试、反复失败。
    而「库记录删了、文件还在」只是浪费几 MB，`storage/` 里的孤儿文件
    可以哪天写个脚本按前缀清（那时也不会误删在用的图，因为库里已经没有它了）。

    所以顺序：**先删记录、提交，再删文件**。文件删失败只记日志。
    """
    key = figure.file_key
    db.delete(figure)
    db.commit()
    storage.delete(key)
    logger.info("图库删除：id=%s key=%s", figure.id, key)
