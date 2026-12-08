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

from sqlalchemy import delete, func, select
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


def build_chunks(
    db: Session,
    document: Document,
    *,
    text: str | None = None,
    source: str | None = None,
) -> int:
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

    ## 调用点分类：按「能否替换成 ensure_chunks」看，而不是按语义看

    **「语义相同」不等于「可以替换」** —— 下面第一组里的 `runner.py` 就是反例：
    它也是「缺块才建」，但它额外要求 savepoint 逐篇隔离 + 吞异常，换过去语义就变了。

    **补缺**（有就跳过）—— 优先用 `rag.ensure_chunks`：

    - `rag.ensure_chunks` —— 综述 / 选题 / qa 共用的批量入口；
    - `services/domain/analysis.py:_chunks` —— 先 `list_chunks`，为空才建（单篇）。
      技术上可换，但单篇调用本来就只有 1 次查询，换了无收益，不动。
      它用 `list_chunks(limit=1000)` 判空（只为「有没有」却捞了行数据），
      与旧 `chunk_count` 同源的浪费；将来要优化应换 `exists` 子查询，而不是 `limit=1`。
    - `services/search/runner.py:327` —— 新建文献逐篇建块，**包在 savepoint 里且吞异常**，
      不能换成 `ensure_chunks`：那个不吞异常，一篇失败会连累同批其它篇，
      而这批是「检索命中后批量导入」，恰恰需要逐篇隔离。
    - `services/experiment_compare.py:136` —— 缺块才建，同样带 per-doc `try/except`
      （单篇失败跳过，不拖垮整次对比），理由与 `runner.py` 相同，也不要合并。

    **重建**（删了重来）—— 必须直接调本函数：

    - `api/v1/rag.py:176` `reindex_document` —— 用户点「重建分块」；
    - `intervention.py:134` `rebuild_index` —— 管理员重建索引（记录 `reversible=False`）；
    - `services/library.py:354` —— 补挂新 PDF 后重建（旧块基于旧文本，必须重切）。

    把「重建」这三处换成 `ensure_chunks` 的后果：「重建分块」按钮对已有分块的文献
    变成永远 no-op，返回「已重建 0 个分块」并静默不干活（`api/v1/rag.py:177` 的
    `if count == 0: raise ApiError(422, ...)` 也随之永不触发）；补挂新 PDF 后检索到的
    仍是旧文本切出来的块。

    **离线脚本（`backend/scripts/` 下 5 处）全部是「重建」**，不是补缺：

    - `apply_zh_abstracts.py:190` —— 合并中英文摘要后重建（摘要文本变了）；
    - `backfill_abstracts.py:399` —— 补全摘要后重建，源码注释已写明
      「摘要变了必须重建分块，否则新内容不会被检索到」；
    - `backfill_fulltext_epmc.py:231` —— 抓到全文、挂上新 PDF 后重建（同 `library.py:354`）；
    - `rebuild_pdf_chunks.py:100` —— 批量重建。**它自己就在防重建的副作用**：已有工艺参数/
      缺陷标注的文献默认跳过（「重建会让字符位置错位」），要 `--force` 才动。
      换成补缺语义后整个脚本变成 no-op（目标文献本来就有块），
      连它的 `--force` / `--dry-run` 也会一起失去意义；
    - `seed_papers.py:389` —— 灌演示数据时建块，等价「新建」，无旧块可失。

    它们都是离线批处理、有 `--dry-run`、失败可重跑，所以**不需要** `ensure_chunks` 的
    幂等保护 —— 也正因如此，它们看起来最没风险，最容易被「顺手统一」掉。

    剩下 31 处都在 `backend/tests/`，语义是「给测试造分块」（等价新建），
    不在上面两类的讨论范围内 —— 列在这里只是为了让这份清单**穷尽**，
    免得有人 grep 到别处又以为漏了。

    综上，「统一成更公共的写法」听起来天然正确，却是代码清理时最容易被做掉、
    上线才发现的动作。所以这里写成调用点清单 + 判据，而不是靠函数命名去暗示。
    """
    settings = get_settings()

    # 提前取出，避免 commit 后属性过期触发懒加载
    document_id = document.id
    owner_id = document.owner_id

    # `source` 描述的是「这段文本从哪来」，影响的是分块来源统计与界面提示
    # （`pdf` / `metadata` / `manual` / `ocr`）。多数调用方不用传，由
    # `resolve_document_text` 自己判；B3-29 的 OCR 路径必须显式传 `"ocr"`，
    # 否则识别出来的文本会被记成 `manual`，与「用户手输」混在一起。
    if text is None:
        resolved_text, detected_source = resolve_document_text(document)
    else:
        resolved_text, detected_source = text, "manual"

    resolved_source = source if source is not None else detected_source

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
                source=resolved_source,
            )
        )

    # in_nested_transaction() 为真说明调用方用 begin_nested() 包着我们，
    # 此时提交权归宿主，我们只 flush。
    if db.in_nested_transaction():
        db.flush()
    else:
        db.commit()
    logger.info(
        "文献 %s 分块完成：%s 块（来源 %s）", document_id, len(drafts), resolved_source
    )
    return len(drafts)


def chunk_count(db: Session, document_id) -> int:
    """某篇文献当前的分块数量。

    ## 为什么用 count(*) 而不是「取全部 id 再 len()」

    旧写法 `len(db.scalars(select(DocumentChunk.id)...).all())` 会把这篇文章的全部分块 id
    搬进内存，只为得到一个数字。

    这个代价在「逐篇调用」的场景下会被放大：`rag.ensure_chunks` 原先是逐篇调本函数的，
    而综述/选题每次都对**全量可见文献**调一次 `ensure_chunks` —— 3000 篇、平均 5 块时，
    一次生成要多传 15000 行。`ensure_chunks` 现已改成批量判定（不再走这里）。

    但仍有两条生产路径逐篇调本函数（`grep -rn 'chunking.chunk_count('` 可验，共 2 处生产
    + 7 处测试）：`experiment_compare._load_chunks`（判断单篇是否缺块）、
    `scripts/rebuild_pdf_chunks.py:86`（批量重建时打印每篇的 `before` 块数）。
    所以本函数本身也该是「只取一个数字」而不是「把 id 捞回来数」。

    ## `select_from` 不是冗余的

    SQLAlchemy 2.x 能从 where 的列引用推断 FROM，但一旦条件被改写成子查询或文本条件，
    就会退化成**没有 FROM 的** `SELECT count(*)`（PG 直接报错或返回 1）。显式写
    `select_from(DocumentChunk)` 是硬保证，改条件时不会把这里带翻。
    """
    return int(
        db.scalar(
            select(func.count())
            .select_from(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
        )
        or 0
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
