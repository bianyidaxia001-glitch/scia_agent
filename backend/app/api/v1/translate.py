import uuid
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.user import User
from app.services import library
from app.services.translate import translate_text, translate_document, extract_keywords

router = APIRouter()

class DocumentRequest(BaseModel):
    document_id: uuid.UUID

def _content(db: Session, user: User, document_id: uuid.UUID) -> str:
    document = library.get_visible(db, user, document_id)
    text = (document.abstract or "").strip()
    if not text:
        raise ApiError(400, "NO_CONTENT", "这篇文献没有可用的正文或摘要")
    return text

@router.post("/text")
def api_translate_text(
    req: DocumentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return translate_text(_content(db, current_user, req.document_id))

@router.post("/summary")
def api_summarize(
    req: DocumentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return translate_document(_content(db, current_user, req.document_id))

@router.post("/keywords")
def api_keywords(
    req: DocumentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return extract_keywords(_content(db, current_user, req.document_id))