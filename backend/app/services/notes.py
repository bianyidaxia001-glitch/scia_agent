"""文献笔记服务（B-4）。

权限口径与文献一致：能看见文献才能给它写笔记；笔记本身只有作者可见（不随文献可见性扩散）。
理由：笔记是"我的理解"，不是文献的公共属性；共享理解应当走团队协作，而不是把私人批注
自动暴露给同组的人。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.document import Document
from app.models.note import DocumentNote
from app.models.user import User
from app.services import library

logger = logging.getLogger(__name__)

MAX_CONTENT_CHARS = 20000


def create_note(
    db: Session,
    *,
    user: User,
    document_id: uuid.UUID,
    content: str,
    title: str | None = None,
    citations: list[dict[str, Any]] | None = None,
    qa_session_id: uuid.UUID | None = None,
    qa_message_id: uuid.UUID | None = None,
    paragraph_index: int | None = None,
    page: int | None = None,
    anchor_before: str | None = None,
    anchor_after: str | None = None,
    comment: str | None = None,
) -> DocumentNote:
    """在某篇可见文献下创建笔记。

    文献不可见时按 404 处理（与文献详情口径一致，不泄露存在性）。

    定位锚点三选一：
    - `paragraph_index` → 段落摘录（逐段对照模式）；
    - `page` → PDF 摘录（原文模式，B3-18）；
    - 都不给 → 问答沉淀。
    段落号与页码**不能同时给**（schema 层已挡 422，这里再兜一次：
    服务层也是公开入口，别处直接调用同样可能传错）。
    """
    document = library.get_visible(db, user, document_id)
    text = (content or "").strip()
    if not text:
        raise ApiError(422, "NOTE_EMPTY", "笔记内容不能为空")
    if len(text) > MAX_CONTENT_CHARS:
        raise ApiError(
            413,
            "NOTE_TOO_LONG",
            f"笔记内容超过 {MAX_CONTENT_CHARS} 字上限（当前 {len(text)} 字）",
        )
    if paragraph_index is not None and page is not None:
        raise ApiError(
            422,
            "NOTE_TWO_LOCATORS",
            "段落号与页码只能给一个：段落摘录用 paragraph_index，PDF 摘录用 page",
        )

    note = DocumentNote(
        document_id=document.id,
        owner_id=user.id,
        qa_session_id=qa_session_id,
        qa_message_id=qa_message_id,
        title=(title or "").strip()[:200] or _default_title(document, text),
        content=text,
        # 快照而非外键：原始分块或消息变动后，笔记里的引用仍能自证出处
        citations=list(citations or []),
        paragraph_index=paragraph_index,
        page=page,
        anchor_before=_clip_anchor(anchor_before),
        anchor_after=_clip_anchor(anchor_after),
        comment=(comment or "").strip() or None,
    )
    db.add(note)
    db.commit()
    db.refresh(note)
    logger.info("创建文献笔记 document=%s note=%s", document.id, note.id)
    return note


def update_note(
    db: Session,
    *,
    user: User,
    note_id: uuid.UUID,
    comment: str | None = None,
    title: str | None = None,
) -> DocumentNote:
    """改批注 / 标题。

    **不允许改 content 与 paragraph_index**：正文一改，锚点就对不上，
    这条摘录会安静地指向另一段 —— 那比删掉它更糟。要改正文请删掉重摘。

    传 `comment=""`（空串）表示清空批注、保留摘录本身的条目。
    """
    note = db.get(DocumentNote, note_id)
    if note is None or note.owner_id != user.id:
        raise ApiError(404, "NOTE_NOT_FOUND", "笔记不存在")

    if comment is not None:
        note.comment = comment.strip() or None
    if title is not None:
        note.title = title.strip()[:200] or note.title

    db.commit()
    db.refresh(note)
    logger.info("更新文献笔记 note=%s", note.id)
    return note


def _clip_anchor(value: str | None) -> str | None:
    """锚点只留前后各 16 字。

    前端已经切过一次，这里再切一次是防绕过前端直接调接口传整段 ——
    锚点存整段既没有定位价值，又会让每行多存几 KB。
    """
    clean = (value or "").strip()
    if not clean:
        return None
    return clean[:16]


def create_from_message(
    db: Session,
    *,
    user: User,
    message_id: uuid.UUID,
    document_id: uuid.UUID,
    title: str | None = None,
) -> DocumentNote:
    """把某条问答回答沉淀为文献笔记，引用一并拍快照。"""
    from app.models.qa import QAMessage, QASession

    message = db.get(QAMessage, message_id)
    if message is None:
        raise ApiError(404, "MESSAGE_NOT_FOUND", "消息不存在")

    session = db.get(QASession, message.session_id)
    if session is None or session.owner_id != user.id:
        # 会话只有创建者可见（含管理员），越权按 404 处理
        raise ApiError(404, "MESSAGE_NOT_FOUND", "消息不存在")

    if message.role != "assistant":
        raise ApiError(422, "NOT_AN_ANSWER", "只能把助手回答沉淀为笔记")

    content = (message.content or "").strip()
    if not content:
        raise ApiError(422, "NOTE_EMPTY", "该回答内容为空，无法沉淀")

    return create_note(
        db,
        user=user,
        document_id=document_id,
        content=content,
        title=title,
        citations=_snapshot_citations(message),
        qa_session_id=session.id,
        qa_message_id=message.id,
    )


def list_notes(
    db: Session, *, user: User, document_id: uuid.UUID
) -> list[DocumentNote]:
    """列出某篇文献下当前用户的笔记（按时间倒序）。"""
    library.get_visible(db, user, document_id)
    return list(
        db.scalars(
            select(DocumentNote)
            .where(
                DocumentNote.document_id == document_id,
                DocumentNote.owner_id == user.id,
            )
            .order_by(DocumentNote.created_at.desc())
        ).all()
    )


#: 全局列表一次最多返回多少条。
#:
#: 200 条约等于「一个研究生一学期认真读的量」。不分页的理由：痕迹条是
#: 「一眼看到我积累了多少」的组件，分页会让那个数字变成「第一页的条数」。
#: 真超过 200 条时截断并在返回里说明（见 `list_my_notes` 的 `truncated`）。
MY_NOTES_LIMIT = 200


def list_my_notes(
    db: Session, *, user: User, limit: int = MY_NOTES_LIMIT
) -> tuple[list[DocumentNote], bool]:
    """当前用户的全部笔记（跨文献，按时间倒序）。返回 (行, 是否被截断)。

    ## 为什么需要这个（B4-18 才发现）

    原来只有「按文献查笔记」。而痕迹条在**没有指定文献**的页面
    （文献库 / 选题 / 检索 / 论文）要显示「我的全部积累」——
    没有这个接口时它只能显示 0 条，且**不报错**：
    用户刚在问答页存了两条笔记，去文献库点「我的痕迹」看到「还没有笔记」。

    ## 为什么不做分页

    见 `MY_NOTES_LIMIT`。真需要翻页时是「笔记管理」功能，不是痕迹条。

    ## 权限

    只按 `owner_id` 过滤，**不 join 文献可见性**：笔记只有作者可见（与
    `list_notes` 的口径一致）。文献被删时笔记随 CASCADE 一起没了，所以
    不存在「看得见笔记、看不见文献」的情况。
    """
    rows = list(
        db.scalars(
            select(DocumentNote)
            .where(DocumentNote.owner_id == user.id)
            .order_by(DocumentNote.created_at.desc())
            .limit(limit + 1)
        ).all()
    )
    truncated = len(rows) > limit
    return rows[:limit], truncated


def get_note(db: Session, *, user: User, note_id: uuid.UUID) -> DocumentNote:
    """取一条笔记。

    ## 为什么需要（F1）

    详情页 `/notes/:id` 直接打开时必须能按 id 取一条。在此之前只有「按文献列出」
    和「我的全部笔记」两条读路径，前端要打开一条只能拉 200 条再 `find` ——
    既慢又在超过 `MY_NOTES_LIMIT` 时**静默找不到**（表现为「这条笔记的链接点开是空白」）。

    ## 为什么 404 而不是 403

    与 `delete_note` 同一口径：越权时不暴露「这条笔记存在」。
    """
    note = db.get(DocumentNote, note_id)
    if note is None or note.owner_id != user.id:
        raise ApiError(404, "NOTE_NOT_FOUND", "笔记不存在")
    return note


def delete_note(db: Session, *, user: User, note_id: uuid.UUID) -> None:
    note = db.get(DocumentNote, note_id)
    if note is None or note.owner_id != user.id:
        raise ApiError(404, "NOTE_NOT_FOUND", "笔记不存在")
    db.delete(note)
    db.commit()


def _snapshot_citations(message) -> list[dict[str, Any]]:
    """把消息里的引用压成可长期保存的快照。

    只保留"核对来源"必需的字段；`chunk_id` 一并留着，方便用户后续再次跳回原文，
    但不作为唯一依据——分块重建后它会失效。
    """
    raw = message.citations if isinstance(message.citations, list) else []
    snapshot: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        snapshot.append(
            {
                "key": item.get("key"),
                "origin": item.get("origin"),
                "title": item.get("document_title") or item.get("attachment_name"),
                "authors": item.get("authors"),
                "year": item.get("year"),
                "venue": item.get("venue"),
                "doi": item.get("doi"),
                "url": item.get("url"),
                "chunk_id": item.get("chunk_id"),
                "chunk_index": item.get("chunk_index"),
                "snippet": item.get("snippet"),
            }
        )
    return snapshot


def _default_title(document: Document, content: str) -> str:
    """默认标题取文献标题 + 正文首句，便于在列表里区分同一篇下的多条笔记。"""
    first_line = content.splitlines()[0].strip()
    head = first_line[:40] if first_line else "笔记"
    doc_title = (document.title or "").strip()[:40]
    return f"{doc_title} · {head}"[:200]
