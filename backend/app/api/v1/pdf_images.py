"""PDF 图表提取（菜单 #4 文献辅助处理的一部分）。

- ``POST /extract``：按文献 id 提取原文里的图片，存入 storage，返回可访问的键列表
- ``GET /{image_key}``：按存储键返回图片，供前端展示

安全约定：只接受 storage 内的键，路径由后端解析；客户端永远不传文件路径。
"""

from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.user import User
from app.core.config import get_settings
from app.services import library, storage
from app.services.pdf_image_extract import extract_images_from_pdf

router = APIRouter()


@router.post("/extract")
def api_extract_images(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, list[str]]:
    """从文献原文中提取图片，返回可访问的键列表。"""
    document = library.get_visible(db, current_user, document_id)
    if not document.file_key:
        raise ApiError(404, "FILE_NOT_AVAILABLE", "这篇文献还没有原文")

    try:
        path = storage.resolve(document.file_key)
    except storage.StorageError as exc:
        raise ApiError(404, "FILE_MISSING", "原文文件已丢失") from exc

    if not path.is_file():
        raise ApiError(404, "FILE_MISSING", "原文文件已丢失")

    images = extract_images_from_pdf(
        str(path),
        document_id=document.id,
        owner_id=current_user.id,
    )
    return {"images": images}


@router.get("/list/{document_id}", summary="列出某篇文献已提取的配图")
def api_list_images(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, list[dict[str, object]]]:
    """列出这篇文献**已经提取过**的配图。

    ## 为什么需要这个端点

    原来只有「抽取」和「取文件」，中间缺一步：用户抽完图之后，
    下次打开页面无从知道有哪些图可看 —— 只能重新抽一遍（重复写盘）。
    图片理解（B5）要有「选一张图来提问」的入口，就必须能列出。

    ## 为什么按目录扫而不是查库

    图片本身没有数据库记录（`pdf_image_extract` 直接落盘），
    路径规则是 `pdf-images/{document_id}/{owner_id}/{hash}.png`。
    按 document_id 那一层扫即可，不需要额外的表。

    **不跨用户**：只在当前用户自己的目录下扫。虽然文献可能 team 可见，
    但图片是抽取产物，别人的抽图结果对他没意义，扫全库还会泄露
    「谁抽过哪些图」。
    """
    document = library.get_visible(db, current_user, document_id)

    root = get_settings().storage_dir_path / "pdf-images" / str(document.id) / str(current_user.id)
    if not root.is_dir():
        return {"images": []}

    images: list[dict[str, object]] = []
    for path in sorted(root.glob("*.png")):
        images.append(
            {
                # key 是相对 storage 根目录的路径，前端拿去调 /pdf_images/{key}
                "key": f"pdf-images/{document.id}/{current_user.id}/{path.name}",
                "name": path.stem[:12],
                "size": path.stat().st_size,
            }
        )
    return {"images": images}


@router.get("/{image_key:path}", response_class=FileResponse)
def api_get_image(
    image_key: str,
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    """按存储键返回图片。

    ``current_user`` 只用于强制登录，不参与取文件；``storage.resolve`` 会
    拒绝目录穿越的键，所以这里不需要再判一次路径合法性。
    """
    try:
        path = storage.resolve(image_key)
    except storage.StorageError as exc:
        raise ApiError(400, "INVALID_IMAGE_KEY", "图片标识不合法") from exc

    if not path.is_file():
        raise ApiError(404, "IMAGE_NOT_FOUND", "图片不存在或已被清理")

    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type)
