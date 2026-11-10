"""引用片段的原文回溯（B-1）。

## 它解决什么问题

问答回答里已经有 `[K编号]` 引用，引用带 `chunk_id` 与 `char_start/char_end`，但前端只展示
一小段 `snippet`。用户想问"这条结论到底出自哪一段"时，看到的是被截断的片段，没法核对上下文。

本模块把"引用 → 完整片段文本 → 命中位置"这条链补齐。

## 为什么高亮位置要靠子串查找，而不是直接算

分块时记录了 chunk 在整个文档中的 `char_start/char_end`，但**没有记录 snippet 在 chunk 内的偏移**。
`snippet` 是检索阶段为了展示而截取的，长度由 `RETRIEVAL_SNIPPET_LENGTH` 决定，可能带省略号。

因此只能用"拿 snippet 的核心部分在 chunk 文本里找"的方式定位。找不到时如实返回
`highlight=None` 并在 note 里说明"未能在片段中精确定位"，而不是随便高亮开头几个字冒充命中。

## 边界

- chunk 是切分单位，跨块上下文取不到。要给出高亮区前后各 80 字，但不会越出本块。
- 文献片段可能来自元数据摘要（`source=metadata`）而非 PDF 正文，这种情况必须在 note 里讲清楚，
  否则用户会以为自己在读原文。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.chunk import DocumentChunk
from app.models.qa import QAAttachment, QAAttachmentChunk
from app.models.user import User
from app.services import library

logger = logging.getLogger(__name__)

ORIGIN_LIBRARY = "library"
ORIGIN_ATTACHMENT = "attachment"

# snippet 常带省略号，取开头这么多个字符做定位锚点；太短容易误命中，太长容易因截断而找不到
_ANCHOR_LENGTH = 24
# 高亮区前后各取多少字作为上下文
_CONTEXT_CHARS = 80


def resolve(
    db: Session,
    *,
    user: User,
    chunk_id: uuid.UUID | str,
    origin: str = ORIGIN_LIBRARY,
    snippet: str | None = None,
) -> dict[str, Any]:
    """返回引用片段的完整文本与命中位置。

    越权访问抛 `ApiError(404)`（与文献详情的口径一致，避免探测他人是否有某个 chunk）。
    """
    from app.core.errors import ApiError

    try:
        identifier = uuid.UUID(str(chunk_id))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ApiError(400, "INVALID_CHUNK_ID", "chunk_id 不是合法的 UUID") from exc

    if origin == ORIGIN_ATTACHMENT:
        chunk = db.get(QAAttachmentChunk, identifier)
        if chunk is None:
            raise ApiError(404, "CHUNK_NOT_FOUND", "引用片段不存在")
        # 附件属于会话，只有上传者本人可看
        if chunk.owner_id != user.id:
            raise ApiError(404, "CHUNK_NOT_FOUND", "引用片段不存在")
        attachment = db.get(QAAttachment, chunk.attachment_id)
        title = attachment.file_name if attachment is not None else "附件"
        text_source = "attachment"
        note_extra = "该片段来自你上传的附件，字符区间为文件内偏移。"
    else:
        chunk = db.get(DocumentChunk, identifier)
        if chunk is None:
            raise ApiError(404, "CHUNK_NOT_FOUND", "引用片段不存在")
        # 走统一可见性校验：不可见时内部抛 404，不泄露存在性
        document = library.get_visible(db, user, chunk.document_id)
        title = document.title
        text_source = chunk.source or "pdf"
        if text_source == "metadata":
            note_extra = (
                "该片段来自文献元数据（标题/摘要），不是 PDF 正文；"
                "库中未挂载含文本层的原文。"
            )
        else:
            note_extra = "该片段来自文献全文分块，字符区间为文档内偏移。"

    anchor = _anchor(snippet)
    highlight = None
    if anchor is not None:
        position = chunk.text.find(anchor)
        if position >= 0:
            highlight = {
                "start": position,
                "end": min(position + len(anchor), len(chunk.text)),
            }
            note_extra += " 已按引用片段定位命中区间。"
        else:
            note_extra += " 未能在片段中精确定位引用位置（片段可能来自改写或跨块拼接），以下展示整块原文。"

    text = chunk.text or ""
    if highlight is None:
        before = ""
        after = ""
    else:
        before = text[max(0, highlight["start"] - _CONTEXT_CHARS) : highlight["start"]]
        after = text[highlight["end"] : highlight["end"] + _CONTEXT_CHARS]

    return {
        "origin": origin,
        "title": title,
        "chunk_index": chunk.chunk_index,
        "text": text,
        "char_start": chunk.char_start,
        "char_end": chunk.char_end,
        "char_count": chunk.char_count,
        "text_source": text_source,
        "highlight": highlight,
        "context_before": before,
        "context_after": after,
        "note": note_extra,
    }


def _anchor(snippet: str | None) -> str | None:
    """从展示用 snippet 里取一段可定位的锚点。

    snippet 形如 "……熔池体积减小、冷却速率上升……"，首尾的省略号必须先剥掉，
    否则一定找不到。剥完若太短（<8 字）则放弃定位——过短的串在长文本里极易误命中。
    """
    if not snippet:
        return None
    cleaned = snippet.strip().strip("…").strip(". ")
    if len(cleaned) < 8:
        return None
    return cleaned[:_ANCHOR_LENGTH]
