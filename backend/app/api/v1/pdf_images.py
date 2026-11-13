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
