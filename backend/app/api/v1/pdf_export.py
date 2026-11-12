import uuid
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.user import User
from app.services import library, storage
from app.services.pdf_to_docx import convert_pdf_to_docx

router = APIRouter()


@router.post("/export-word")
def export_pdf_to_word(
        document_id: uuid.UUID,
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
):
    # 1. 查库校验权限
    document = library.get_visible(db, current_user, document_id)
    if not document.file_key:
        raise ApiError(404, "FILE_NOT_AVAILABLE", "这篇文献还没有原文")

    # 2. 从 storage 解析真实路径
    try:
        path = storage.resolve(document.file_key)
        if not path.exists():
            raise ApiError(404, "FILE_MISSING", "原文文件已丢失")
    except storage.StorageError:
        raise ApiError(404, "FILE_MISSING", "原文文件已丢失")

    # 3. 转换
    docx_stream = convert_pdf_to_docx(str(path))
    return StreamingResponse(
        docx_stream,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename=converted.docx"}
    )