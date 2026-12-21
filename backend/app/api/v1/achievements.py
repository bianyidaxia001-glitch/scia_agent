"""成果展示与 PPT 接口（菜单 #11）。

## 这是策展表，不是聚合视图

成果不是自动从论文/实验表里拼出来的，而是用户手动**提名**的。
理由：不是所有实验都值得进组会 PPT，这个筛选必须由人做（详见 `models/research.py`）。

## PPT 导出的诚实性

- `/ppt/availability` 先自检 `python-pptx` 装没装，没装就明说并给安装命令；
- 没有可导成果时导出返回 400，不产出只有封面的空文件骗人；
- 导出的是真 .pptx，可在 PowerPoint / WPS 里编辑，不是图片拼贴。

## 讲解稿的版本（B5-25，2026-12-04）

`POST /script` 由「纯函数返回」改成「生成并落成新版本」：

| `?async=` | 返回 | 说明 |
|---|---|---|
| `false`（默认）| `201` + `ScriptDetail` | 同步等 10–30 秒，脚本/测试/不想轮询的调用方 |
| `true` | `202` + `JobAccepted` | 前端。进度在右下角浮窗，关掉页面也不丢 |

`GET /scripts` 列历史版本（**不含正文**），`GET /scripts/{id}` 取全文，
`DELETE /scripts/{id}` 删一个版本。三条都在 `/{achievement_id}` 之前声明。

## 路由顺序

`/board`、`/script`、`/scripts/*`、`/ppt/*`、`/reorder` 都是静态路径前缀，
必须全部声明在 `/{achievement_id}` 之前。
"""

from __future__ import annotations

import logging
import uuid

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.job import JobKind, JobStatus
from app.models.research import AchievementKind
from app.models.user import User
from app.schemas.achievement import (
    PptOutlineRequest,
    AchievementBoard,
    AchievementCreateRequest,
    AchievementPublic,
    AchievementUpdateRequest,
    PptExportAvailability,
    PptExportRequest,
    PptInspectResult,
    PptOperation,
    PptReviseReport,
    ScriptDetail,
    ScriptRequest,
    ScriptSummary,
    ScriptVersionPage,
)
from app.schemas.job import JobAccepted
from app.services import achievement as achievement_service
from app.services import ppt_outline
from app.services import achievement_script
from app.services import job_runner
from app.services import jobs as jobs_service
from app.services import ppt_revise

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/achievements", tags=["成果展示与 PPT（菜单 #11）"])


def _owner_display(db: Session, owner_id: uuid.UUID) -> str | None:
    owner = db.get(User, owner_id)
    if owner is None:
        return None
    return owner.full_name or owner.username


def _to_public(db: Session, item) -> AchievementPublic:
    data = achievement_service.to_public(item)
    data.owner_display_name = _owner_display(db, item.owner_id)
    return data


@router.get("/board", response_model=AchievementBoard, summary="成果看板（按类型分组）")
def get_board(
    project_id: uuid.UUID | None = Query(
        default=None, description="只看该课题的成果；不传 = 全部"
    ),
    uncategorized: bool = Query(default=False, description="只看未分类（未归任何课题）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AchievementBoard:
    """一页看到全部成果，按论文/实验/图表等类型分组。

    `empty_kinds` 列出还没有数据的类型，前端可显示「暂无，去添加」而不是留白。

    **看板也要支持课题过滤**：成果页读的是 /board 而不是 list 接口，
    只给 list 加过滤会让「切课题后成果页没变」—— 而成果页恰恰是最该跟着变的
    （它就是「这个课题做出了什么」的答案）。
    """
    board = achievement_service.build_board(
        db, user, project_id=project_id, uncategorized=uncategorized
    )
    for group in board.groups:
        for item in group.items:
            item.owner_display_name = _owner_display(db, item.owner_id)
    return board


def _to_script_detail(row) -> ScriptDetail:
    """ORM 行 → 响应模型。

    `model` 在表里可空、在响应里是字符串（历史客户端按 string 用），
    这里统一把 None 折成空串，避免前端出现 `null` 拼进文案。
    """
    return ScriptDetail(
        id=row.id,
        title=row.title,
        focus=row.focus or "",
        only_include_in_ppt=bool(row.only_include_in_ppt),
        char_count=row.char_count,
        estimated_minutes=row.estimated_minutes,
        covered_count=row.covered_count,
        model=row.model or "",
        project_id=row.project_id,
        created_at=row.created_at,
        script=row.script,
        opening=row.opening or "",
        highlights=[str(item) for item in (row.highlights or [])],
    )


@router.post(
    "/script",
    status_code=status.HTTP_201_CREATED,
    summary="生成组会讲解稿（可直接照读，每次生成存为一个版本）",
    response_model=None,
    responses={
        201: {"model": ScriptDetail, "description": "同步模式：生成完成并已保存"},
        202: {"model": JobAccepted, "description": "异步模式：轮询 GET /jobs/{id}"},
    },
)
def generate_script(
    payload: ScriptRequest,
    background: BackgroundTasks,
    async_mode: bool = Query(
        default=False,
        alias="async",
        description="true = 立即返回 202 + job_id，后台生成；false = 同步等待结果（旧行为）",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """把成果清单写成一份组会能直接念的稿子，**并存成一个新版本**。

    素材来源是成果看板（`list_achievements`）：**用户已经挑过一遍的**那些，
    不是从论文/实验表里自动捞。理由和成果表本身一致——讲什么由人定。

    ## 为什么默认同步还留着

    脚本、测试、以及任何「不想轮询」的调用方都要能用。两种模式**跑的是同一段
    代码**（同一个 job handler），同步只是在同一进程内把它跑完再读结果 ——
    这样不会出现「两条链路，其中一条慢慢腐坏」。

    素材为空返回 400 且**不落空行**；模型未配置返回 503。
    """
    job = jobs_service.enqueue(
        db,
        owner=user,
        kind=JobKind.achievement_script.value,
        title=f"生成组会讲解稿：{payload.focus.strip() or '按成果清单组织'}"[:256],
        project_id=payload.project_id,
        payload={
            "focus": payload.focus,
            "only_include_in_ppt": payload.only_include_in_ppt,
            # A5：`None` 时**不放这个键**，让 job payload 与旧版完全一致 ——
            # 有测试断言 payload 的形状，塞一个 null 进去会让它变成另一种形状。
            **(
                {
                    "material": {
                        "experiment_record_ids": [
                            str(x) for x in payload.material.experiment_record_ids
                        ],
                        "document_ids": [str(x) for x in payload.material.document_ids],
                    }
                }
                if payload.material
                else {}
            ),
        },
        progress_total=len(achievement_script.SCRIPT_STAGES),
    )

    if async_mode:
        background.add_task(job_runner.run_job, job.id)
        accepted = JobAccepted(
            job_id=job.id,
            kind=job.kind,
            title=job.title,
            message="讲解稿正在后台生成，可以关掉页面，回来再选版本",
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=jsonable_encoder(accepted),
        )

    job_runner.run_job(job.id, session=db)
    db.refresh(job)
    if job.status == JobStatus.failed.value:
        # 把 job 的错误翻回业务异常，状态码与改造前一致
        raise ApiError(
            achievement_script.error_status(job.error_code or "SCRIPT_FAILED"),
            job.error_code or "SCRIPT_FAILED",
            job.error or "讲解稿生成失败",
        )
    if job.status == JobStatus.cancelled.value:
        raise ApiError(409, "JOB_CANCELLED", "任务已取消")
    if not job.result_ref:
        raise ApiError(500, "NO_RESULT", "任务成功但没有结果，属于实现缺陷，请反馈")
    row = achievement_script.get_script(db, uuid.UUID(job.result_ref), user)
    if row is None:
        raise ApiError(500, "NO_RESULT", "任务结果已不存在")
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_to_script_detail(row)),
    )


@router.get(
    "/scripts",
    response_model=ScriptVersionPage,
    summary="讲解稿历史版本（不含正文）",
)
def list_scripts(
    project_id: uuid.UUID | None = Query(
        default=None, description="只看该课题的稿子；不传 = 全部"
    ),
    uncategorized: bool = Query(default=False, description="只看未分类（未归任何课题）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ScriptVersionPage:
    """我的历史版本，按时间倒序。用于「换一版之前先看看上一版还在不在」。"""
    rows = achievement_script.list_scripts(
        db, user, project_id=project_id, uncategorized=uncategorized
    )
    items = [ScriptSummary.model_validate(row) for row in rows]
    return ScriptVersionPage(items=items, total=len(items))


@router.get(
    "/scripts/{script_id}",
    response_model=ScriptDetail,
    summary="讲解稿某一版全文",
)
def get_script_version(
    script_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ScriptDetail:
    """按 id 取全文。别人的版本一律 404（不做存在性探针）。"""
    row = achievement_script.get_script(db, script_id, user)
    if row is None:
        raise ApiError(404, "SCRIPT_NOT_FOUND", "这一版讲解稿不存在")
    return _to_script_detail(row)


@router.delete(
    "/scripts/{script_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除讲解稿某一版",
)
def delete_script_version(
    script_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """删掉一个版本。删了不能恢复 —— 稿子是生成产物，不做软删除。"""
    row = achievement_script.get_script(db, script_id, user)
    if row is None:
        raise ApiError(404, "SCRIPT_NOT_FOUND", "这一版讲解稿不存在")
    achievement_script.delete_script(db, row)
    logger.info("用户 %s 删除讲解稿版本 %s", user.id, script_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/ppt/availability",
    response_model=PptExportAvailability,
    summary="PPT 导出能力自检",
)
def ppt_availability(
    only_include_in_ppt: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PptExportAvailability:
    """前端在显示「导出 PPT」按钮前先问这个。

    `available=false` 表示 python-pptx 没装，`how_to_fix` 给出安装命令，
    前端应当禁用按钮并显示原因，而不是点了才报错。
    """
    return achievement_service.export_availability(db, user, only_include_in_ppt)


@router.post("/ppt/export", summary="导出组会 PPT（.pptx）")
def export_ppt(
    payload: PptExportRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """生成并下载 .pptx。

    没有可导出成果时返回 400 而不是空文件 —— 空 PPT 让人误以为导成功了。
    """
    content, filename = achievement_service.build_pptx(
        db, user, payload, theme_id=payload.theme
    )
    # 文件名含中文，用 RFC 5987 的 filename* 编码，避免某些浏览器下载成乱码
    from urllib.parse import quote

    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return Response(
        content=content,
        media_type=(
            "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        ),
        headers={"Content-Disposition": disposition},
    )


def _resolve_figure_keys(
    db: Session, user: User, figure_ids: list[uuid.UUID]
) -> tuple[list[str], list[str]]:
    """把图库 id 换成存储键，返回 `(keys, hints)`。

    ## 为什么在图库这一层换，而不是让前端传存储键

    `FigureBrief` **不暴露 `file_key`**（它只给 id 与元数据）。让前端传存储键
    等于把内部键暴露出去：前端一旦能拼出 `storage/` 下的路径，就只能靠
    `storage.resolve` 的目录穿越检查兜底，而它不校验归属 —— 换个 key 就能读到
    别人的附件。所以前端只认识业务 id，归属校验在这里做。

    ## 为什么找不到只跳过、不 404

    一份 PPT 里有 8 张图，其中 1 张被删了。按 `get_owned_figure` 的做法整单 404
    会让用户「什么也下载不到」，而他明明只是少一张图。**少一张是缺图，失败是没结果。**

    提示文案不说「没有权限」：那等于确认了「这个 id 存在但不是你的」，
    与 `get_owned_figure` 用 404 不用 403 是同一个理由。
    """
    if not figure_ids:
        return [], []

    from sqlalchemy import select  # noqa: PLC0415 - 本文件只此一处用 select

    from app.models.library_figure import LibraryFigure

    # 2026-12-21（全面检查 P3-8）：一次 in_() 取回全部图，不再循环 db.get。
    unique_ids = list(dict.fromkeys(figure_ids))
    found = {
        figure.id: figure
        for figure in db.scalars(
            select(LibraryFigure).where(LibraryFigure.id.in_(unique_ids))
        ).all()
    }
    keys: list[str] = []
    missing = 0
    for figure_id in figure_ids:
        figure = found.get(figure_id)
        # 归属校验：不是自己的按「不存在」处理，不提示权限
        if figure is None or figure.owner_id != user.id or not figure.file_key:
            missing += 1
            continue
        keys.append(figure.file_key)

    hints: list[str] = []
    if missing:
        hints.append(f"有 {missing} 张图不在你的图库里或已被删除，已跳过")
    return keys, hints


@router.get("/ppt/options", summary="PPT 主题与学术模板清单")
def ppt_options(
    user: User = Depends(get_current_user),  # noqa: ARG001 - 只用于登录校验（2026-12-21，P3-6）
) -> dict[str, object]:
    """给前端下拉用的主题 + 模板清单。

    ## 为什么单独一个端点而不是写死在前端

    主题与模板的「标签 / 说明 / 节结构」都在后端定义（`ppt_theme` /
    `ppt_templates`）。前端写死一份副本，改后端时必然忘同步 ——
    症状是「选了模板 A，导出的却是模板 B 的骨架」，且不报错。

    2026-12-21：补登录依赖（P3-6）；前端「成果展示」页登录后才调它。
    """
    from app.services import ppt_templates, ppt_theme

    return {
        "themes": ppt_theme.options(),
        "templates": ppt_templates.options(),
        "default_theme": ppt_theme.DEFAULT_THEME_ID,
        # W2-5：每套主题的色板（前端「组会 PPT 预览」按它上色，与导出同一份值）
        "theme_palettes": ppt_theme.palettes(),
    }


@router.post("/ppt/outline", summary="按大纲制作 PPT（.pptx）")
def build_ppt_from_outline(
    payload: PptOutlineRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """按用户手写的大纲从零生成 .pptx，结构与成果看板无关。

    与 `/ppt/export` 并存而不合并：导出要求「看板里有成果」，制作只吃大纲。
    两者都不依赖数据库里的成果条目，所以**不看成果表**——但要看图库：
    `payload.figures` 是图库 id，要换成存储键才能嵌图（见 `_resolve_figure_keys`）。
    """
    figure_keys, figure_hints = _resolve_figure_keys(db, current_user, payload.figures)

    content, filename, hints = ppt_outline.build_outline_pptx(
        title=payload.title,
        subtitle=payload.subtitle,
        author=payload.author,
        outline=payload.outline,
        theme_id=payload.theme,
        template_id=payload.template,
        figures=figure_keys,
    )
    hints = [*figure_hints, *hints]
    from urllib.parse import quote

    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    headers = {"Content-Disposition": disposition}

    # ## 提示为什么走 header
    #
    # 响应体是 .pptx 二进制，塞不进 JSON。三个选项：
    #   ① 改成 base64 JSON —— 文件变大 33%，前端还要解码，为一条提示不值；
    #   ② 只写日志 —— 用户看不到，等于没有；
    #   ③ 放 header —— 零成本，前端读得到。
    #
    # 中文必须 URL 编码：HTTP header 只能是 latin-1，直接放中文会让
    # Starlette 抛 UnicodeEncodeError（表现为「导出成功但连接中断」）。
    # 前端用 `decodeURIComponent` 还原。
    if hints:
        headers["X-Ppt-Hints"] = quote(" | ".join(hints))

    return Response(
        content=content,
        media_type=(
            "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        ),
        headers=headers,
    )


@router.post("/reorder", summary="按给定顺序重排成果")
def reorder_achievements(
    ordered_ids: list[uuid.UUID],
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, int]:
    """拖拽排序后一次性提交新顺序。只影响属于当前用户的记录。"""
    changed = achievement_service.reorder(db, user, ordered_ids)
    return {"updated": changed}


@router.get(
    "", response_model=list[AchievementPublic], summary="成果列表（可按类型筛）"
)
def list_achievements(
    kind: AchievementKind | None = Query(default=None, description="按类型筛选"),
    include_in_ppt: bool | None = Query(
        default=None, description="只看进 PPT 的 / 只看不进 PPT 的"
    ),
    project_id: uuid.UUID | None = Query(
        default=None, description="只看该课题的成果；不传 = 全部"
    ),
    uncategorized: bool = Query(default=False, description="只看未分类（未归任何课题）"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[AchievementPublic]:
    items = achievement_service.list_achievements(
        db,
        user,
        kind=kind,
        include_in_ppt=include_in_ppt,
        project_id=project_id,
        uncategorized=uncategorized,
    )
    return [_to_public(db, item) for item in items]


@router.post(
    "",
    response_model=AchievementPublic,
    status_code=status.HTTP_201_CREATED,
    summary="提名一条成果",
)
def create_achievement(
    payload: AchievementCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AchievementPublic:
    item = achievement_service.create_achievement(db, user, payload)
    logger.info("用户 %s 新增成果 %s", user.id, item.id)
    return _to_public(db, item)


@router.get(
    "/{achievement_id}", response_model=AchievementPublic, summary="成果详情"
)
def get_achievement(
    achievement_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AchievementPublic:
    item = achievement_service.get_owned_achievement(db, achievement_id, user)
    return _to_public(db, item)


@router.patch(
    "/{achievement_id}", response_model=AchievementPublic, summary="修改成果"
)
def update_achievement(
    achievement_id: uuid.UUID,
    payload: AchievementUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AchievementPublic:
    item = achievement_service.get_owned_achievement(db, achievement_id, user)
    item = achievement_service.update_achievement(db, item, payload)
    return _to_public(db, item)


@router.delete(
    "/{achievement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除成果",
)
def delete_achievement(
    achievement_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    item = achievement_service.get_owned_achievement(db, achievement_id, user)
    achievement_service.delete_achievement(db, item)
    logger.info("用户 %s 删除成果 %s", user.id, achievement_id)


# ---------------------------------------------------------------- PPT 修改（D7）
#
# 需求方原话：「导出 PPT，再制作 PPT 吧，也可以加个 PPT 修改的功能。
#           你不管是接 MCP、WPS 的还是啥的，就做这个修改。」
# 决策 D-06：本地 python-pptx 实现，不接 WPS / MCP。


@router.post(
    "/ppt/inspect",
    response_model=PptInspectResult,
    summary="读取上传的 PPT 结构（改之前先看有什么）",
)
async def inspect_ppt(
    file: UploadFile = File(..., description=".pptx 文件"),
    _user: User = Depends(get_current_user),
) -> PptInspectResult:
    """返回页数与每页标题。前端据此渲染「要改哪一页」的选择器。

    先看再改：不预览就让人填页号，等于让人猜。
    """
    data = await file.read()
    if not data:
        raise ApiError(400, "PPTX_EMPTY", "文件是空的")
    if len(data) > 40 * 1024 * 1024:
        raise ApiError(400, "PPTX_TOO_LARGE", "文件超过 40 MB，浏览器端处理更合适")
    result = ppt_revise.inspect(data)
    return PptInspectResult(**result)


@router.post("/ppt/revise", summary="修改 PPT 并下载（.pptx）")
async def revise_ppt(
    file: UploadFile = File(..., description=".pptx 文件"),
    operations: str = Form(
        ...,
        description='修改操作 JSON 数组，如 [{"kind":"replace_text","old":"旧","new":"新"}]',
    ),
    _user: User = Depends(get_current_user),
) -> Response:
    """按顺序应用修改后回传文件。

    操作走 multipart 的文本字段而不是 JSON body：文件必须走 multipart，
    让操作也带在同一个请求里，避免前端先传文件拿 token 再发第二次。
    """
    data = await file.read()
    if not data:
        raise ApiError(400, "PPTX_EMPTY", "文件是空的")

    import json

    try:
        raw_ops = json.loads(operations)
    except json.JSONDecodeError as exc:
        raise ApiError(400, "PPTX_BAD_OPS", f"operations 不是合法 JSON：{exc}") from exc
    if not isinstance(raw_ops, list):
        raise ApiError(400, "PPTX_BAD_OPS", "operations 必须是数组")

    parsed = [PptOperation(**item).model_dump(exclude_none=True) for item in raw_ops]
    content, report = ppt_revise.revise(data, parsed)

    from urllib.parse import quote

    stem = (file.filename or "成果汇报.pptx").rsplit(".", 1)[0]
    filename = f"{stem}_已修改.pptx"
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    # 报告放在自定义头里，前端能读到「命中几处」给用户反馈
    return Response(
        content=content,
        media_type=(
            "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        ),
        headers={
            "Content-Disposition": disposition,
            # ensure_ascii=True 是必须的：HTTP 头按 latin-1 编码，
            # 报告里的中文（old/new）会让 Starlette 在写头时抛 UnicodeEncodeError → 500。
            # 转成 \uXXXX 后前端 JSON.parse 仍能正确还原。
            "X-Ppt-Report": json.dumps(report, ensure_ascii=True),
        },
    )
