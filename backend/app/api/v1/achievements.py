"""成果展示与 PPT 接口（菜单 #11）。

## 这是策展表，不是聚合视图

成果不是自动从论文/实验表里拼出来的，而是用户手动**提名**的。
理由：不是所有实验都值得进组会 PPT，这个筛选必须由人做（详见 `models/research.py`）。

## PPT 导出的诚实性

- `/ppt/availability` 先自检 `python-pptx` 装没装，没装就明说并给安装命令；
- 没有可导成果时导出返回 400，不产出只有封面的空文件骗人；
- 导出的是真 .pptx，可在 PowerPoint / WPS 里编辑，不是图片拼贴。

## 路由顺序

`/board`、`/ppt/*`、`/reorder` 都是静态路径，必须全部声明在 `/{achievement_id}` 之前。
"""

from __future__ import annotations

import logging
import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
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
    ScriptRequest,
    ScriptResponse,
)
from app.services import achievement as achievement_service
from app.services import ppt_outline
from app.services import achievement_script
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
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AchievementBoard:
    """一页看到全部成果，按论文/实验/图表等类型分组。

    `empty_kinds` 列出还没有数据的类型，前端可显示「暂无，去添加」而不是留白。
    """
    board = achievement_service.build_board(db, user)
    for group in board.groups:
        for item in group.items:
            item.owner_display_name = _owner_display(db, item.owner_id)
    return board


@router.post(
    "/script",
    response_model=ScriptResponse,
    summary="生成组会讲解稿（可直接照读）",
)
def generate_script(
    payload: ScriptRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ScriptResponse:
    """把成果清单写成一份组会能直接念的稿子。

    素材来源是成果看板（`list_achievements`）：**用户已经挑过一遍的**那些，
    不是从论文/实验表里自动捞。理由和成果表本身一致——讲什么由人定。

    素材为空时返回 400 而不是生成一篇空话；模型未配置返回 503。
    """
    items = achievement_service.list_achievements(
        db,
        user,
        include_in_ppt=True if payload.only_include_in_ppt else None,
    )
    material = [
        {
            "kind": item.kind,
            "kind_label": achievement_service.KIND_LABELS.get(item.kind, item.kind),
            "title": item.title,
            "description": item.description,
            "highlights": item.highlights or [],
        }
        for item in items
    ]

    try:
        script, highlights, opening, model = achievement_script.generate_script(
            material, focus=payload.focus
        )
    except achievement_script.ScriptError as exc:
        status_code = {
            "empty": 400,
            "not_configured": 503,
            "network": 504,
        }.get(exc.kind, 502)
        from app.core.errors import ApiError

        raise ApiError(status_code, "SCRIPT_FAILED", str(exc)) from exc

    char_count = len("".join(script.split()))
    return ScriptResponse(
        script=script,
        highlights=highlights,
        opening=opening,
        char_count=char_count,
        estimated_minutes=achievement_script.estimate_minutes(script),
        covered_count=min(len(material), achievement_script.MAX_ITEMS),
        model=model,
    )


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
    content, filename = achievement_service.build_pptx(db, user, payload)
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


@router.post("/ppt/outline", summary="按大纲制作 PPT（.pptx）")
def build_ppt_from_outline(
    payload: PptOutlineRequest,
    _user: User = Depends(get_current_user),
) -> Response:
    """按用户手写的大纲从零生成 .pptx，结构与成果看板无关。

    与 `/ppt/export` 并存而不合并：导出要求「看板里有成果」，制作只吃大纲。
    两者都不依赖数据库里的成果条目，所以这个接口不需要 db。
    """
    content, filename = ppt_outline.build_outline_pptx(
        title=payload.title,
        subtitle=payload.subtitle,
        author=payload.author,
        outline=payload.outline,
    )
    from urllib.parse import quote

    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return Response(
        content=content,
        media_type=(
            "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        ),
        headers={"Content-Disposition": disposition},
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
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[AchievementPublic]:
    items = achievement_service.list_achievements(
        db, user, kind=kind, include_in_ppt=include_in_ppt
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
# 学长原话：「导出 PPT，再制作 PPT 吧，也可以加个 PPT 修改的功能。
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
