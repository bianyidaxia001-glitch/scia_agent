"""文档分块（FR2.3 片段级检索与 FR2.5 引用锚点的基础）。

切分策略（可解释、可复现）：
1. 归一化空白并记录每个段落在**归一化文本**中的字符区间；
2. 按段落贪心聚合到接近 CHUNK_SIZE；单段超长时按中英文句读再切；
3. 相邻块保留 CHUNK_OVERLAP 字符重叠，避免跨块语义被截断；
4. 每个块保存 char_start/char_end，因此**任何引用都能精确定位回原文位置**。

数据来源如实区分：
- `pdf`：从已上传 PDF 抽取全文后切分；
- `metadata`：文献本身没有原文（DOI/BibTeX/手工录入），只有元数据+摘要，此时只对
  「标题+作者+刊名+摘要」做分块，并在 source 字段如实标注，避免让人误以为有全文。
"""

import logging
import re
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.services.text_fold import unfold_pdf_lines

logger = logging.getLogger(__name__)

_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；!?;])\s*|\n+")


@dataclass(slots=True)
class ChunkDraft:
    """待落库的分块草稿。"""

    index: int
    text: str
    char_start: int
    char_end: int


def normalize_text(text: str) -> str:
    """归一化空白但保留段落分隔（连续空行折叠为一个换行分隔）。"""
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    unified = re.sub(r"[ \t\u3000]+", " ", unified)
    unified = re.sub(r"\n{2,}", "\n\n", unified)
    return unified.strip()


def _spans(text: str) -> list[tuple[int, int]]:
    """按段落切分并返回 (start, end) 区间。"""
    spans: list[tuple[int, int]] = []
    position = 0
    for paragraph in _PARAGRAPH_SPLIT_RE.split(text):
        if not paragraph.strip():
            position += len(paragraph) + 2
            continue
        start = text.find(paragraph, position)
        if start < 0:
            start = position
        end = start + len(paragraph)
        spans.append((start, end))
        position = end
    return spans


def _split_long_span(text: str, start: int, end: int, size: int) -> list[tuple[int, int]]:
    """把超长段落按句读切分为不超过 size 的区间。"""
    pieces: list[tuple[int, int]] = []
    cursor = start
    segment = text[start:end]
    for match in _SENTENCE_SPLIT_RE.finditer(segment):
        stop = start + match.end()
        if stop - cursor >= size:
            pieces.append((cursor, stop))
            cursor = stop
    if cursor < end:
        pieces.append((cursor, end))

    # 仍超长的片段（例如没有标点的长串）按定长硬切
    result: list[tuple[int, int]] = []
    for piece_start, piece_end in pieces:
        while piece_end - piece_start > size:
            result.append((piece_start, piece_start + size))
            piece_start += size
        if piece_end > piece_start:
            result.append((piece_start, piece_end))
    return result


def split_text(text: str, *, size: int | None = None, overlap: int | None = None) -> list[ChunkDraft]:
    """把文本切分为带字符区间的分块草稿。"""
    settings = get_settings()
    size = size or settings.CHUNK_SIZE
    overlap = overlap if overlap is not None else settings.CHUNK_OVERLAP
    overlap = max(0, min(overlap, size // 2))

    normalized = normalize_text(text)
    if not normalized:
        return []

    spans: list[tuple[int, int]] = []
    for start, end in _spans(normalized):
        if end - start <= size:
            spans.append((start, end))
        else:
            spans.extend(_split_long_span(normalized, start, end, size))

    drafts: list[ChunkDraft] = []
    current_start: int | None = None
    current_end: int | None = None

    def flush() -> None:
        nonlocal current_start, current_end
        if current_start is None or current_end is None or current_end <= current_start:
            return
        drafts.append(
            ChunkDraft(
                index=len(drafts),
                text=normalized[current_start:current_end],
                char_start=current_start,
                char_end=current_end,
            )
        )
        tail = current_end
        # 带重叠地开启下一块；重叠区计入新块容量，保证块长度始终不超过 size
        current_start = max(0, tail - overlap)
        current_end = current_start

    for start, end in spans:
        cursor = start
        while cursor < end:
            if current_start is None:
                current_start = cursor
            # 当前块的右边界不会超过 current_start + size（重叠区占用容量）
            next_end = min(end, current_start + size)
            current_end = next_end
            cursor = next_end
            if current_end - current_start >= size:
                flush()

    flush()

    # 丢弃纯噪声块（例如只有页眉数字），避免污染检索
    return [draft for draft in drafts if len(draft.text.strip()) >= 20]


def resolve_document_text(document: Document) -> tuple[str, str]:
    """返回 (文本, 来源)。有 PDF 原文则用原文，否则退化为元数据+摘要。"""
    if document.file_key:
        from app.services import storage
        from app.services.metadata.pdf import MetadataExtractionError, extract_pdf_text

        try:
            path = storage.resolve(document.file_key)
        except Exception as exc:  # noqa: BLE001 - 键非法等情况退化为元数据
            logger.warning("文献 %s 的文件键不可用，退化为元数据分块：%s", document.id, exc)
        else:
            if path.is_file():
                try:
                    text = extract_pdf_text(path)
                except MetadataExtractionError as exc:
                    logger.warning("文献 %s 正文抽取失败，退化为元数据分块：%s", document.id, exc)
                else:
                    if text.strip():
                        # PDF 文本层是「一行一个换行」的排版结果，不是段落。
                        # 不还原折行的话，分块会按视觉行切开：
                        # 块文本变成「［/收稿日期/］/2025-12-16」这种碎片，
                        # 检索片段读不成句，喂给模型的上下文也被噪声占掉一半。
                        return unfold_pdf_lines(text), "pdf"

    parts = [document.title or ""]
    if document.authors:
        parts.append("作者：" + "、".join(str(item) for item in document.authors))
    if document.venue:
        parts.append(f"来源：{document.venue}")
    if document.year:
        parts.append(f"年份：{document.year}")
    if document.abstract:
        parts.append("摘要：" + document.abstract)
    if document.keywords:
        parts.append("关键词：" + "、".join(str(item) for item in document.keywords))
    return "\n\n".join(part for part in parts if part.strip()), "metadata"


def _detach_chunk_references(db: Session, document_id) -> None:
    """把指向该文献分块的抽取结果改为「不挂块」，让分块可以安全删除。

    只影响 `process_parameters` / `defect_annotations` 的 `chunk_id` 字段，
    它们的 `document_id + char_start/char_end` 原样保留，重建后仍能按区间定位。
    """
    from sqlalchemy import update

    from app.models.domain import DefectAnnotation, ProcessParameter

    # SQLite 的 UPDATE ... WHERE chunk_id IN (子查询) 要求子查询可独立求值，
    # 这里先取 id 列表再 IN，避免个别版本把它优化成相关子查询而报错。
    stale_ids = list(
        db.scalars(select(DocumentChunk.id).where(DocumentChunk.document_id == document_id)).all()
    )
    if not stale_ids:
        return
    for model in (ProcessParameter, DefectAnnotation):
        result = db.execute(
            update(model).where(model.chunk_id.in_(stale_ids)).values(chunk_id=None)
        )
        if result.rowcount:
            logger.info(
                "文献 %s 重建分块：%s 条 %s 的 chunk_id 置空",
                document_id,
                result.rowcount,
                model.__tablename__,
            )


def build_chunks(db: Session, document: Document, *, text: str | None = None) -> int:
    """（重建）某篇文献的分块，返回分块数量。

    事务语义（踩过的坑，别改）：本函数**默认自己 commit**，因为绝大多数调用点
    是「重建索引」这类独立动作，调用方不想操心事务。但有一类调用方是在
    `with db.begin_nested()` 的 savepoint 里调它的（`search/runner.import_hits`
    为了让单篇建块失败不连累其他篇）——那种情况下**不能 commit**：
    savepoint 内 commit 会直接关掉外层事务，之后任何属性访问都要发查询，
    于是紧接着的日志语句 `logger.info(... document.id ...)` 会抛
    `InvalidRequestError: Can't operate on closed transaction`，再被调用方的
    `except Exception` 吞掉，表现为「日志说建块失败、实际块却建上了」的假故障。

    所以这里按「是否在 savepoint 内」分流：在 savepoint 内只 flush（把 SQL 发出去、
    让主键可用），提交权留给 savepoint 的宿主；不在 savepoint 内才 commit。

    `document_id` 在 commit/flush 之前先取成局部变量，是因为 commit 会让 ORM
    属性过期，之后读 `document.id` 会触发一次懒加载 —— 在事务已关闭的场景下
    这正是上面那个异常的触发点。
    """
    settings = get_settings()

    # 提前取出，避免 commit 后属性过期触发懒加载
    document_id = document.id
    owner_id = document.owner_id

    if text is None:
        resolved_text, source = resolve_document_text(document)
    else:
        resolved_text, source = text, "manual"

    drafts = split_text(resolved_text)[: settings.CHUNK_MAX_PER_DOCUMENT]

    # 先解开外部对旧分块的引用，再删分块。
    #
    # ## 为什么必须这一步（否则重建直接 500）
    #
    # `process_parameters.chunk_id` 与 `defect_annotations.chunk_id` 都有
    # `ForeignKey("document_chunks.id")`。SQLite 连接上开了
    # `PRAGMA foreign_keys=ON`，于是 `DELETE FROM document_chunks` 会撞
    # `IntegrityError: FOREIGN KEY constraint failed` —— 表现为「某几篇文献
    # 点重建分块 / 传全文永远失败」，而其它文献正常（没有任何抽取结果就不受影响）。
    # 实测：材料方向 10 篇全文文献共 576 条工艺参数 + 348 条缺陷标注全部挂在这些块上。
    #
    # ## 为什么是置 NULL 而不是删掉这两张表的行
    #
    # 这两张表的定位锚点是 `document_id + char_start/char_end`（相对全文归一化文本），
    # `chunk_id` 只是「这条抽取来自哪个块」的弱引用，本来就允许为空。
    # 块都重建了，旧的 chunk_id 必然失效；置空无损，删行才会真丢数据。
    _detach_chunk_references(db, document_id)

    db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
    for draft in drafts:
        db.add(
            DocumentChunk(
                document_id=document_id,
                owner_id=owner_id,
                chunk_index=draft.index,
                text=draft.text,
                text_search=draft.text.lower(),
                char_start=draft.char_start,
                char_end=draft.char_end,
                char_count=len(draft.text),
                source=source,
            )
        )

    # in_nested_transaction() 为真说明调用方用 begin_nested() 包着我们，
    # 此时提交权归宿主，我们只 flush。
    if db.in_nested_transaction():
        db.flush()
    else:
        db.commit()
    logger.info("文献 %s 分块完成：%s 块（来源 %s）", document_id, len(drafts), source)
    return len(drafts)


def chunk_count(db: Session, document_id) -> int:
    """某篇文献当前的分块数量。"""
    return len(
        db.scalars(select(DocumentChunk.id).where(DocumentChunk.document_id == document_id)).all()
    )


def list_chunks(db: Session, document_id, *, limit: int = 200) -> list[DocumentChunk]:
    """按序号列出文献分块。"""
    return list(
        db.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index)
            .limit(limit)
        ).all()
    )
