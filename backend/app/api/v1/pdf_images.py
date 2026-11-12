# 把原来的文件全选，用下面这段完整替换（顺便加了返回图片的GET接口）
import uuid
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.user import User
from app.services import library, storage
from app.services.pdf_image_extract import extract_images_from_pdf
import io

router = APIRouter()


@router.post("/extract")
def api_extract_images(
        document_id: uuid.UUID,
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
):
    document = library.get_visible(db, current_user, document_id)
    if not document.file_key:
        raise ApiError(404, "FILE_NOT_AVAILABLE", "这篇文献还没有原文")

    try:
        path = storage.resolve(document.file_key)
        if not path.exists():
            raise ApiError(404, "FILE_MISSING", "原文文件已丢失")
    except storage.StorageError:
        raise ApiError(404, "FILE_MISSING", "原文文件已丢失")

    images = extract_images_from_pdf(str(path), owner_id=current_user.id)
    return {"images": images}


# 👇 这是补上的接口：前端拿着提取出来的 key，通过这个接口把图片显示出来
@router.get("/{image_key:path}")
def api_get_image(
        image_key: str,
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
):
    try:
        # 从 storage 里读取流
        stream = storage.open_stream(image_key)
        return StreamingResponse(stream, media_type="image/jpeg")  # 大部分是jpeg或png
    except Exception:
        raise ApiError(404, "IMAGE_NOT_FOUND", "图片不存在或已被清理")