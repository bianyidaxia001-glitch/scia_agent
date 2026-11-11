from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from app.api.deps import get_current_user
from app.services.translate import translate_document, extract_keywords

router = APIRouter()

class TranslateRequest(BaseModel):
    text: str

@router.post("/summary")
def api_translate_summary(req: TranslateRequest, current_user = Depends(get_current_user)):
    try:
        result = translate_document(req.text)
        return {"code": 200, "msg": "success", "data": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/keywords")
def api_extract_keywords(req: TranslateRequest, current_user = Depends(get_current_user)):
    try:
        result = extract_keywords(req.text)
        return {"code": 200, "msg": "success", "data": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))