"""问答会话附件（上传即分块，可基于文件内容作答）。

设计边界：
- 附件**只服务所在会话**，不写入文献库，因此不参与文献去重、图谱与外部检索；
- 文本抽取后按与文献一致的分块策略（含 char_start/char_end 锚点）切分，
  所以「基于附件作答」的引用同样能回溯到文件内的字符区间；
- 支持的类型与大小上限由配置决定；不支持的类型/抽取为空**明确报错**，不静默跳过。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.audit import AuditAction
from app.models.qa import QAAttachment, QAAttachmentChunk, QASession
from app.models.user import User
from app.services import chunking, rag, storage
from app.services.audit import record_audit
from app.services.metadata.pdf import MetadataExtractionError, extract_pdf_text

logger = logging.getLogger(__name__)

SUFFIX_LIST_HINT = "PDF（.pdf）/ Word（.docx）/ 文本类（.txt/.md/.csv/.json/.log/.yaml）"

PDF_SUFFIXES = {".pdf"}
DOCX_SUFFIXES = {".docx"}
TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".json", ".log", ".yaml", ".yml"}


@dataclass(slots=True)
class AttachmentHit:
    """命中的附件片段及其可溯源信息。"""

    chunk: QAAttachmentChunk
    attachment: QAAttachment
    score: float
    matched_terms: list[str] = field(default_factory=list)
    snippet: str = ""
    snippet_start: int = 0


def supported_suffixes() -> list[str]:
    """配置允许的附件类型（前端据此提示可上传的文件）。"""
    raw = get_settings().QA_ATTACHMENT_SUFFIXES or ""
    return [item.strip().lower() for item in raw.split(",") if item.strip()]


def _check_owned(session: QASession, actor: User) -> None:
    """会话归属校验：非本人一律 404（与问答会话口径一致，不泄露存在性）。"""
    if session.owner_id != actor.id:
        raise ApiError(404, "QA_SESSION_NOT_FOUND", "问答会话不存在")


def extract_text(path: Path, suffix: str) -> tuple[str, str]:
    """抽取文件文本，返回 (文本, 来源)。来源用于如实标注（pdf / docx / text）。"""
    if suffix in PDF_SUFFIXES:
        try:
            return extract_pdf_text(path), "pdf"
        except MetadataExtractionError as exc:
            raise ApiError(422, "ATTACHMENT_PARSE_FAILED", str(exc)) from exc

    if suffix in DOCX_SUFFIXES:
        from app.services.metadata.docx import extract_docx_text

        try:
            return extract_docx_text(path), "docx"
        except MetadataExtractionError as exc:
            raise ApiError(422, "ATTACHMENT_PARSE_FAILED", str(exc)) from exc

    raw = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding), "text"
        except UnicodeDecodeError:
            continue
    # 兜底：以替换字符解码，保证不因个别字节失败而拒绝纯文本文件
    return raw.decode("utf-8", errors="replace"), "text"


def upload_attachment(
    db: Session,
    *,
    session: QASession,
    actor: User,
    filename: str,
    stream: BinaryIO,
    mime_type: str | None = None,
) -> QAAttachment:
    """保存附件 → 抽取文本 → 分块落库，返回附件记录。"""
    _check_owned(session, actor)
    settings = get_settings()

    suffix = Path(filename or "").suffix.lower()
    allowed = supported_suffixes()
    if suffix not in allowed:
        raise ApiError(
            415,
            "UNSUPPORTED_FILE_TYPE",
            f"仅支持 {SUFFIX_LIST_HINT} 类型的附件（当前：{suffix or '无扩展名'}）",
        )

    stored = storage.save_stream(
        stream,
        filename=filename,
        owner_id=actor.id,
        max_bytes=settings.QA_ATTACHMENT_MAX_BYTES,
        prefix="qa-attachments",
    )

    path = storage.resolve(stored.key)
    try:
        text, text_source = extract_text(path, suffix)
    except ApiError:
        storage.delete(stored.key)
        raise

    drafts = chunking.split_text(text)[: settings.QA_ATTACHMENT_MAX_CHUNKS]
    if not text.strip() or not drafts:
        storage.delete(stored.key)
        raise ApiError(
            422,
            "ATTACHMENT_TEXT_EMPTY",
            "未能从该文件中抽取到可用文本（可能是扫描版 PDF、纯图片 Word 或空文件），"
            "请改用含文本层的文件",
        )

    attachment = QAAttachment(
        session_id=session.id,
        owner_id=actor.id,
        file_name=(stored.name or "未命名文件")[:255],
        file_key=stored.key,
        mime_type=(mime_type or None) and mime_type[:128],
        size_bytes=stored.size,
        text_source=text_source,
        char_count=len(text),
        chunk_count=len(drafts),
        status="ready",
    )
    db.add(attachment)
    db.flush()

    for draft in drafts:
        db.add(
            QAAttachmentChunk(
                attachment_id=attachment.id,
                session_id=session.id,
                owner_id=actor.id,
                chunk_index=draft.index,
                text=draft.text,
                text_search=draft.text.lower(),
                char_start=draft.char_start,
                char_end=draft.char_end,
                char_count=len(draft.text),
            )
        )

    record_audit(
        db,
        action=AuditAction.qa_attachment_upload,
        actor=actor,
        target_type="qa_attachment",
        target_id=attachment.id,
        reason=f"上传问答附件「{attachment.file_name}」",
        detail={
            "session_id": str(session.id),
            "size_bytes": stored.size,
            "text_source": text_source,
            "chunk_count": len(drafts),
        },
    )
    db.commit()
    db.refresh(attachment)
    logger.info("问答附件已入库：%s（%s 块）", attachment.file_name, attachment.chunk_count)
    return attachment


def list_attachments(db: Session, *, session: QASession) -> list[QAAttachment]:
    """会话附件列表（按上传时间正序）。"""
    return list(
        db.scalars(
            select(QAAttachment)
            .where(QAAttachment.session_id == session.id)
            .order_by(QAAttachment.created_at.asc())
        ).all()
    )


def delete_attachment(db: Session, *, actor: User, attachment_id: uuid.UUID) -> dict[str, Any]:
    """删除附件（含分块与文件）。非本人附件按 404 处理。"""
    attachment = db.get(QAAttachment, attachment_id)
    if attachment is None or attachment.owner_id != actor.id:
        raise ApiError(404, "QA_ATTACHMENT_NOT_FOUND", "附件不存在")

    db.query(QAAttachmentChunk).filter(
        QAAttachmentChunk.attachment_id == attachment.id
    ).delete()
    record_audit(
        db,
        action=AuditAction.qa_attachment_delete,
        actor=actor,
        target_type="qa_attachment",
        target_id=attachment.id,
        reason=f"删除问答附件「{attachment.file_name}」",
        detail={"session_id": str(attachment.session_id), "chunk_count": attachment.chunk_count},
    )
    db.delete(attachment)
    db.commit()
    storage.delete(attachment.file_key)
    return {"deleted_attachment_id": str(attachment_id)}


def search_attachment_chunks(
    db: Session, *, session_id: uuid.UUID, query: str, limit: int = 8
) -> list[AttachmentHit]:
    """在会话附件内按关键词检索片段（打分与文献分块同口径）。"""
    settings = get_settings()
    terms = rag.tokenize(query)[: rag.MAX_QUERY_TERMS]
    if not terms:
        return []

    conditions = [
        QAAttachmentChunk.session_id == session_id,
        QAAttachment.status == "ready",
        or_(*[QAAttachmentChunk.text_search.like(f"%{term}%") for term in terms]),
    ]
    rows = db.execute(
        select(QAAttachmentChunk, QAAttachment)
        .join(QAAttachment, QAAttachment.id == QAAttachmentChunk.attachment_id)
        .where(*conditions)
        .limit(limit * 20)
    ).all()

    hits: list[AttachmentHit] = []
    for chunk, attachment in rows:
        matched, score = rag.score_chunk(
            text_lower=chunk.text_search,
            title_lower=(attachment.file_name or "").lower(),
            terms=terms,
        )
        if not matched:
            continue
        snippet, snippet_start = rag.make_snippet(
            chunk.text,
            matched,
            length=settings.RETRIEVAL_SNIPPET_LENGTH,
            total_start=chunk.char_start,
        )
        hits.append(
            AttachmentHit(
                chunk=chunk,
                attachment=attachment,
                score=score,
                matched_terms=matched,
                snippet=snippet,
                snippet_start=snippet_start,
            )
        )

    hits.sort(key=lambda item: item.score, reverse=True)
    return hits[:limit]


def session_chunk_total(db: Session, *, session_id: uuid.UUID) -> int:
    """会话附件已建立的分块总数（用于如实的范围提示）。"""
    return (
        db.scalar(
            select(func.count())
            .select_from(QAAttachmentChunk)
            .where(QAAttachmentChunk.session_id == session_id)
        )
        or 0
    )
