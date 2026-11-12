import uuid
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.services import library
from app.core.errors import ApiError
from app.services.translate import translate_text, summarize_text, extract_keywords

router = APIRouter()

@router.post("/text/{document_id}")
def api_translate(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    document = library.get_visible(db, document_id, current_user)
    text = document.abstract or ""
    if not text.strip():
        raise ApiError(400, "NO_CONTENT", "这篇文献没有可用的正文或摘要")
    return translate_text(text)

@router.post("/summarize/{document_id}")
def api_summarize(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    document = library.get_visible(db, document_id, current_user)
    text = document.abstract or ""
    if not text.strip():
        raise ApiError(400, "NO_CONTENT", "这篇文献没有可用的正文或摘要")
    return summarize_text(text)

@router.post("/keywords/{document_id}")
def api_keywords(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    document = library.get_visible(db, document_id, current_user)
    text = document.abstract or ""
    if not text.strip():
        raise ApiError(400, "NO_CONTENT", "这篇文献没有可用的正文或摘要")
    return extract_keywords(text)