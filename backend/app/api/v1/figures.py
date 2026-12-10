"""科研绘图的导出加工（B5-11 / B5-12）。

## 为什么 PNG 要过一遍后端

浏览器的 `canvas.toDataURL('image/png')` **无法写入物理尺寸信息**。
PNG 的 pHYs 块（像素密度）不在 Canvas API 的暴露范围内 ——
导出的 PNG 在 Photoshop / Word / 期刊投稿系统里显示的一律是 72 dpi，
即使用户在界面上选了 300 dpi、像素数也确实够。

后果很具体：期刊要求「300 dpi 以上」，编辑部用工具一查是 72 dpi，
直接退修；而学生看着文件属性里的「2102×1182 像素」觉得没问题。

Pillow 写这个字段只有一行（`im.save(buf, "PNG", dpi=(dpi, dpi))`），
所以加工放后端。**不做任何重采样**：像素数由前端按物理尺寸算好，
后端只补元数据 —— 重采样会让线条变模糊，那是画质问题。

## SVG 不需要走这里

SVG 是矢量，没有 dpi 概念（尺寸写在 `width`/`height` 属性里，
单位可以是 mm）。所以 SVG 导出纯前端完成，见 `useFigureIO.exportSvg`。
"""

from __future__ import annotations

import io
import json
import logging
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.experiment import ExperimentRecord
from app.models.user import User
from app.schemas.figure_library import (
    FigureBrief,
    FigurePage,
    FigureUpdateRequest,
)
from app.services import experiment_chart, figure_library, storage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/figures", tags=["科研绘图"])

#: 单文件上限。2102×1182 的 300dpi PNG 约 300KB；600dpi 双栏约 1.5MB。
#: 10MB 足够，再大说明前端把尺寸算错了（或有人直接调接口传别的图）。
MAX_BYTES = 10 * 1024 * 1024

#: 允许的 dpi 范围。低于 72 没意义，高于 1200 是手滑。
MIN_DPI = 72
MAX_DPI = 1200


@router.post(
    "/export/png",
    summary="给导出的 PNG 写入物理尺寸（B5-11）",
    response_class=Response,
)
async def stamp_png_dpi(
    file: UploadFile = File(..., description="前端 canvas 导出的 PNG 字节"),
    dpi: int = Form(..., description="要写入的物理分辨率，通常 300 或 600"),
    current_user: User = Depends(get_current_user),
) -> Response:
    """把 PNG 的 pHYs 块改写成指定 dpi，**不重采样**。

    ## 为什么校验「是不是真的 PNG」

    这个接口把用户上传的字节原样交回（只改元数据）。不校验的话，
    它就成了一个「任意文件上传 + 回显」的通道 —— 把 HTML 传进来、
    再让别人下载，就是存储型 XSS 的经典构造。
    所以这里读前 8 个字节比对 PNG magic，不符就 422。

    ## 为什么读 PNG 头而不是用 Pillow 的 `verify`

    `verify()` 要把整个文件解一遍，10MB 的图会占几百毫秒且吃内存。
    只需确认「是 PNG」这一个事实，magic 足够；真正的解码交给
    `Image.open` —— 它失败时会抛 `UnidentifiedImageError`，那也是 422。
    """
    from PIL import Image, UnidentifiedImageError

    if dpi < MIN_DPI or dpi > MAX_DPI:
        raise ApiError(422, "DPI_OUT_OF_RANGE", f"dpi 要在 {MIN_DPI}–{MAX_DPI} 之间（收到 {dpi}）")

    data = await file.read()
    if len(data) == 0:
        raise ApiError(422, "EMPTY_FILE", "收到的文件是空的")
    if len(data) > MAX_BYTES:
        raise ApiError(
            413,
            "FILE_TOO_LARGE",
            f"文件超过 {MAX_BYTES // 1024 // 1024} MB。前端按物理尺寸算出的像素不该这么大",
        )
    # PNG magic：89 50 4E 47 0D 0A 1A 0A
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ApiError(
            422,
            "NOT_A_PNG",
            "只接受 PNG。SVG 与 JPEG 不需要写 dpi（矢量本身的尺寸就是物理尺寸）",
        )

    try:
        image = Image.open(io.BytesIO(data))
        # 转成 RGBA 会改像素；只有带透明通道的图需要保留 alpha，
        # 其余保持原模式 —— 这里不调 convert，直接原样保存
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", dpi=(dpi, dpi))
    except UnidentifiedImageError as error:
        raise ApiError(
            422, "CORRUPT_PNG", "这个文件头看着像 PNG，但内容解不开（可能传输中被截断）"
        ) from error
    except OSError as error:
        raise ApiError(422, "PNG_SAVE_FAILED", f"写 dpi 失败：{error}") from error

    logger.info(
        "绘图导出写 dpi：user=%s dpi=%s 入=%s 字节 出=%s 字节",
        current_user.id,
        dpi,
        len(data),
        buffer.tell(),
    )
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={
            # `attachment` + `nosniff`：这个响应会把用户上传的内容回显出去，
            # 必须禁止浏览器按内容猜类型（否则 PNG 里夹 HTML 会被当页面执行）
            "Content-Disposition": 'attachment; filename="figure.png"',
            "X-Content-Type-Options": "nosniff",
        },
    )


# --------------------------------------------------------------------------
# 我的图库（B5-30）
# --------------------------------------------------------------------------
#
# ## 路由声明顺序
#
# `GET /figures`（列表）与 `GET /figures/{figure_id}` 段数不同，不冲突。
# 但 `POST /figures`（新建）与 `POST /figures/export/png` 是同前缀下的
# 静态段 vs 更深路径 —— 都显式声明，不依赖匹配顺序。
#
# `GET /figures/{figure_id}/file` 放最后：它是最深的一条，
# 放前面也不会抢，但排在一起更好读。


@router.post(
    "",
    response_model=FigureBrief,
    status_code=status.HTTP_201_CREATED,
    summary="把一张图存进图库",
)
async def create_library_figure(
    file: UploadFile = File(..., description="PNG 字节"),
    title: str = Form("未命名图"),
    source: str = Form("upload", description="chart / composite / upload"),
    chart_kind: str | None = Form(None),
    width: int | None = Form(None),
    height: int | None = Form(None),
    dpi: int | None = Form(None),
    note: str | None = Form(None),
    project_id: uuid.UUID | None = Form(None),
    source_id: uuid.UUID | None = Form(
        None, description="实验记录 id（source=experiment 时必填）"
    ),
    chart_spec: str | None = Form(
        None, description="出图参数与数据快照（JSON 字符串，source=experiment 时用）"
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FigureBrief:
    """存图。

    `width/height/dpi` 由前端报（`canvas` 知道自己的像素与设定 dpi），
    后端不解码 —— 解一张 1.5MB 的 PNG 只为读尺寸要几百毫秒，
    而列表页要的只是「单栏还是双栏」这个量级的信息。
    """
    # `chart_spec` 走 Form 传 JSON 字符串：multipart 没有「对象」这种字段类型。
    # 解析失败给 422 而不是静默忽略 —— 静默忽略会存下一张「说是来自实验、
    # 但没有任何数据依据」的图，那种图的重算入口会永远显示不出 stale。
    parsed_spec: dict | None = None
    if chart_spec:
        try:
            loaded = json.loads(chart_spec)
        except json.JSONDecodeError as error:
            raise ApiError(422, "CHART_SPEC_INVALID", f"chart_spec 不是合法 JSON：{error.msg}") from error
        if not isinstance(loaded, dict):
            raise ApiError(422, "CHART_SPEC_INVALID", "chart_spec 必须是 JSON 对象")
        parsed_spec = loaded

    if source == figure_library.FigureSource.experiment and source_id is None:
        raise ApiError(
            422,
            "EXPERIMENT_FIGURE_NEEDS_SOURCE",
            "来自实验的图必须带 source_id（否则数据变了没法判断）",
        )

    # UploadFile 的底层是 SpooledTemporaryFile，直接当 BinaryIO 用
    figure = figure_library.create_figure(
        db,
        current_user,
        stream=file.file,
        filename=file.filename or "figure.png",
        content_type=file.content_type,
        title=title,
        source=source,
        chart_kind=chart_kind,
        width=width,
        height=height,
        dpi=dpi,
        note=note,
        project_id=project_id,
        source_id=source_id,
        chart_spec=parsed_spec,
    )
    return FigureBrief.model_validate(figure)


def _with_stale(db: Session, rows: list) -> list[FigureBrief]:
    """给「来自实验」的图算上 `is_stale`（D1）。

    ## 为什么在接口层算，不落库

    `is_stale` 存成列的话，**每次改实验记录都要回头刷一遍图库** ——
    那是一个必然漏刷的同步点（改实验的代码路径有五处：PATCH、CSV 导入、
    批量改指标、从方案生成、撤销）。漏刷的表现是「数据明明变了，
    角标却不亮」，而那正是这个功能唯一要回答的问题。

    现算的代价是每次列表多一次实验查询 —— 一页最多 60 条图，
    但**实验只查一次**（同 owner 全量），随后逐图比对是纯内存操作。

    ## 为什么只查一次实验

    逐图各查一次的话，一页 60 条图就是 60 次查询，而它们读的是同一批数据。
    """
    items = [FigureBrief.model_validate(row) for row in rows]
    stale_targets = [
        (index, item)
        for index, item in enumerate(items)
        if item.source == figure_library.FigureSource.experiment
        and item.source_id is not None
        and item.chart_spec is not None
    ]
    if not stale_targets:
        return items

    # 一次取出该用户全部实验（图库是「我的」，所以 owner 就是当前用户）。
    #
    # 直接查表而不用 `experiment_service.list_records`：后者的签名要一个
    # `User` 对象（为了判 admin 与拼 owner 过滤），而这里只有 owner_id。
    # 为了绕这个去造一个假 User 会在权限判断上留下一个「看起来像用户、
    # 其实不是」的对象 —— 那是比多写一行 select 更糟的债。
    owner_id = rows[0].owner_id
    records = list(
        db.scalars(
            select(ExperimentRecord).where(ExperimentRecord.owner_id == owner_id)
        ).all()
    )
    for index, _item in stale_targets:
        items[index].is_stale = experiment_chart.figure_is_stale(
            items[index].chart_spec, records
        )
    return items


@router.get(
    "",
    response_model=FigurePage,
    summary="我的图库（按时间倒序）",
)
def list_library_figures(
    q: str | None = Query(None, description="搜标题与备注"),
    source: str | None = Query(None, description="chart / composite / upload"),
    project_id: uuid.UUID | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=60),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FigurePage:
    rows, total = figure_library.list_figures(
        db,
        current_user,
        q=q,
        source=source,
        project_id=project_id,
        page=page,
        page_size=page_size,
    )
    return FigurePage(
        items=_with_stale(db, rows),
        total=total,
        page=page,
        page_size=page_size,
    )


@router.patch(
    "/{figure_id}",
    response_model=FigureBrief,
    summary="改名 / 改备注 / 换课题",
)
def update_library_figure(
    figure_id: uuid.UUID,
    payload: FigureUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FigureBrief:
    """只改元数据，不动图本身。

    「换图」不提供 —— 那会让已经在用这张图的地方（PPT、成果页）悄悄变样。
    要换就再存一张。
    """
    figure = figure_library.get_owned_figure(db, figure_id, current_user)
    updated = figure_library.update_figure(
        db,
        figure,
        title=payload.title,
        note=payload.note,
        project_id=payload.project_id,
        # pydantic 的 `model_fields_set` 是「这次请求里真的带了哪些字段」，
        # 用它区分「没传 project_id」与「传了 null（移出课题）」
        project_id_set="project_id" in payload.model_fields_set,
    )
    return FigureBrief.model_validate(updated)


@router.delete(
    "/{figure_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="从图库删除（不可撤销）",
)
def delete_library_figure(
    figure_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """删除。

    **没有自动清理，只有这个口子** —— 引用计数没做对会删掉在用的图
    （见 `models/library_figure.py`）。所以前端必须二次确认。
    """
    figure = figure_library.get_owned_figure(db, figure_id, current_user)
    figure_library.delete_figure(db, figure)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{figure_id}/file",
    response_class=FileResponse,
    summary="读取图库里的图（下载）",
)
def get_library_figure_file(
    figure_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """返回 PNG 字节。

    `attachment` + `nosniff`：这条响应回显的是用户上传过的内容。
    虽然入库时已经验过 PNG magic，但**不能只靠入库校验** ——
    历史数据里可能有绕过（比如早期版本没验），而 `inline` 返回等于
    给自己留一个「PNG 里夹 HTML 被当页面执行」的口子。
    """
    figure = figure_library.get_owned_figure(db, figure_id, current_user)
    path = storage.resolve(figure.file_key)
    if not path.is_file():
        raise ApiError(
            404, "FIGURE_FILE_MISSING", "图片文件缺失。可以删掉这条记录重新存一张"
        )
    # 用原始文件名（用户认得），但剥掉路径成分 —— 它来自客户端，
    # 可能含 `../` 或 `\`，直接塞 header 既会乱码也可能被当路径
    safe_name = Path(figure.filename or path.name).name or path.name
    return FileResponse(
        path,
        media_type="image/png",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(safe_name)}",
            "X-Content-Type-Options": "nosniff",
        },
    )
