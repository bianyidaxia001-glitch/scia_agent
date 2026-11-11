from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from app.api.deps import get_current_user
from app.services.pdf_image_extract import extract_images_from_pdf
import os

router = APIRouter()


class ExtractImageRequest(BaseModel):
    pdf_path: str


@router.post("/extract")
def api_extract_images(req: ExtractImageRequest, current_user=Depends(get_current_user)):
    if not os.path.exists(req.pdf_path):
        raise HTTPException(status_code=404, detail="PDF 文件不存在")

    try:
        images = extract_images_from_pdf(req.pdf_path)
        return {"code": 200, "msg": "success", "data": images}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))