from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from app.api.deps import get_current_user
from app.services.pdf_to_docx import convert_pdf_to_docx
import os

router = APIRouter()


@router.get("/export-word/{pdf_path:path}")
def export_pdf_to_word(pdf_path: str, current_user=Depends(get_current_user)):
    """
    接收 PDF 文件路径，返回生成的 Word 文件供下载。
    """
    # 安全检查，防止路径穿越
    if not os.path.exists(pdf_path):
        raise HTTPException(status_code=404, detail="PDF 文件不存在")

    try:
        docx_stream = convert_pdf_to_docx(pdf_path)
        return StreamingResponse(
            docx_stream,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f"attachment; filename=converted.docx"}
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))