"""文献库业务服务：可见性、去重、合并（FR2.1 / FR2.2 / FR2.4）。

可见性规则（visibility）：
- admin 可见全部；
- member 可见「自己上传的全部」+「团队可见」+「公开」；
- guest 可见「自己上传的」+「公开」。
不可见与不存在统一返回 404，避免通过响应差异探测他人私有文献的存在性。

修改规则：仅上传者本人或管理员；否则 403 并写审计（由接口层负责留痕）。
"""

import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import and_, delete, func, or_, select, true, update
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.chunk import DocumentChunk
from app.models.document import Document, DocumentVisibility
from app.models.domain import DefectAnnotation, ProcessParameter
from app.models.note import DocumentNote
from app.models.search import SearchHit
from app.models.user import User, UserRole
from app.services import storage
from app.services.pdf_image_extract import clear_images
from app.services.metadata.dedup import (
    build_dedup_key,
    normalize_doi,
    normalize_tags,
    tags_to_text,
    title_key,
)
from app.services.metadata.types import PaperMetadata

logger = logging.getLogger(__name__)

# 原文补挂（见 attach_fulltext）：只接受 PDF；抽出的文本短于该长度视为「无文本层」，
# 避免把扫描版 PDF 的空壳当成全文入库。
FULLTEXT_SUFFIX = ".pdf"
MIN_FULLTEXT_CHARS = 200


@dataclass(slots=True)
class DuplicateHit:
    """命中的重复/疑似重复文献。"""

    document: Document
    reason: str
    #: 该文献对请求者是否可见。指纹命中可能来自他人的私有库 —— 此时不暴露归属人。
    visible: bool = True


def visible_condition(user: User):
    """构造可见范围过滤条件（供列表查询复用）。"""
    if user.role == UserRole.admin.value:
        return true()

    if user.role == UserRole.guest.value:
        return or_(
            Document.owner_id == user.id,
            Document.visibility == DocumentVisibility.public.value,
        )

    return or_(
        Document.owner_id == user.id,
        Document.visibility.in_(
            [DocumentVisibility.team.value, DocumentVisibility.public.value]
        ),
    )


def is_visible(user: User, document: Document) -> bool:
    """单条文献的可见性判定。"""
    if user.role == UserRole.admin.value or document.owner_id == user.id:
        return True
    if document.visibility == DocumentVisibility.public.value:
        return True
    return (
        document.visibility == DocumentVisibility.team.value
        and user.role == UserRole.member.value
    )


def can_modify(user: User, document: Document) -> bool:
    """是否可修改/删除该文献。"""
    return user.role == UserRole.admin.value or document.owner_id == user.id


def get_visible(db: Session, user: User, document_id: uuid.UUID) -> Document:
    """按可见范围读取文献，不可见按不存在处理。"""
    document = db.get(Document, document_id)
    if document is None or not is_visible(user, document):
        raise ApiError(404, "DOCUMENT_NOT_FOUND", "文献不存在或您无权访问")
    return document


def get_modifiable(db: Session, user: User, document_id: uuid.UUID) -> Document:
    """读取并要求可修改（用于编辑/删除/合并）。"""
    document = get_visible(db, user, document_id)
    if not can_modify(user, document):
        raise ApiError(403, "PERMISSION_DENIED", "只能修改自己上传的文献")
    return document


def find_owned_duplicate(
    db: Session,
    *,
    owner_id: uuid.UUID,
    dedup_key: str,
    file_sha256: str | None = None,
) -> DuplicateHit | None:
    """在同一上传者范围内查找重复：优先文件指纹，其次元数据键。"""
    if file_sha256:
        existing = db.scalar(
            select(Document).where(
                Document.owner_id == owner_id, Document.file_sha256 == file_sha256
            )
        )
        if existing is not None:
            return DuplicateHit(document=existing, reason="file_hash")

    existing = db.scalar(
        select(Document).where(Document.owner_id == owner_id, Document.dedup_key == dedup_key)
    )
    if existing is not None:
        reason = "doi" if dedup_key.startswith("doi:") else "title_year"
        return DuplicateHit(document=existing, reason=reason)
    return None


def find_possible_duplicates(
    db: Session,
    *,
    requester: User,
    metadata: PaperMetadata,
    file_sha256: str | None = None,
    exclude_id: uuid.UUID | None = None,
    limit: int = 5,
) -> list[DuplicateHit]:
    """查找疑似重复（跨用户，用于提示合并）。

    匹配分两条路，边界不同：

    - **元数据（标题 / DOI）只在本人的可见范围内查**。看不见的私有文献连存在性都不该暴露。
    - **文件指纹不受可见性限制**。sha256 相同就是同一份字节，而请求者手里正拿着这份文件 ——
      告诉他「库里已有同一份」不泄露内容；反过来，标题/DOI 都可能抽错（首页基金标注、
      扫描件无 DOI），只有指纹是确定的。2026-11-22 功能测试就是靠这条发现的漏洞：
      member-a 存过的 PDF，member-b 再传一次，因为标题被抽成「国家社会科学基金重大项目」，
      两个条件同时落空，于是静默多存一份。

    命中后 `visible` 标出该文献对请求者是否可见，由 DTO 决定要不要露出归属人。
    """
    metadata_conditions = []
    normalized_title = title_key(metadata.title)
    if normalized_title:
        metadata_conditions.append(Document.title_key == normalized_title)
    normalized_doi = normalize_doi(metadata.doi)
    if normalized_doi:
        metadata_conditions.append(Document.dedup_key == f"doi:{normalized_doi}")

    clauses = []
    if metadata_conditions:
        clauses.append(and_(visible_condition(requester), or_(*metadata_conditions)))
    if file_sha256:
        clauses.append(Document.file_sha256 == file_sha256)
    if not clauses:
        return []

    stmt = select(Document).where(or_(*clauses))
    if exclude_id is not None:
        stmt = stmt.where(Document.id != exclude_id)
    rows = db.scalars(stmt.limit(limit)).all()

    hits: list[DuplicateHit] = []
    for row in rows:
        # 原因按「最有说服力」排序：指纹 > DOI > 标题，避免同一份文件显示成「标题相同」
        if file_sha256 and row.file_sha256 == file_sha256:
            reason = "file_hash"
        elif normalized_doi and row.dedup_key == f"doi:{normalized_doi}":
            reason = "doi"
        else:
            reason = "title_year"
        hits.append(
            DuplicateHit(document=row, reason=reason, visible=is_visible(requester, row))
        )
    return hits


def build_document(
    *,
    owner: User,
    metadata: PaperMetadata,
    source_type: str,
    visibility: str,
    tags: list[str],
    file_key: str | None = None,
    file_name: str | None = None,
    file_size: int | None = None,
    file_sha256: str | None = None,
) -> Document:
    """由元数据构造文献实体（不入库）。"""
    normalized_doi = normalize_doi(metadata.doi)
    return Document(
        title=(metadata.title or "未命名文献").strip()[:512],
        authors=list(metadata.authors),
        year=metadata.year,
        venue=metadata.venue,
        doi=normalized_doi,
        abstract=metadata.abstract,
        keywords=list(metadata.keywords),
        url=metadata.url,
        source_type=source_type,
        metadata_confidence=metadata.confidence,
        file_key=file_key,
        file_name=file_name,
        file_size=file_size,
        file_sha256=file_sha256,
        dedup_key=build_dedup_key(
            doi=normalized_doi, title=metadata.title, year=metadata.year
        ),
        title_key=title_key(metadata.title),
        tags=normalize_tags(tags),
        tags_text=tags_to_text(tags),
        owner_id=owner.id,
        visibility=visibility,
    )


def delete_document(db: Session, document: Document) -> None:
    """删除文献，并清理它派生的全部数据。

    为什么必须手工清理（这段注释是给未来的自己看的）：

    `Document` 没有定义任何 relationship，从表也没配 ORM 级联；数据库层虽然
    迁移里写了 `ON DELETE CASCADE`，但 SQLite 默认 `PRAGMA foreign_keys=OFF`，
    实际并不生效。只调 `db.delete(document)` 会把分块、参数、缺陷、笔记全部留成孤儿：
    检索因为 `INNER JOIN documents` 不会命中它们，于是既不报错也不可见，只是表无限膨胀。

    清理顺序有依赖：参数/缺陷通过 `chunk_id` 引用分块，必须早于分块删除。
    """
    document_id = document.id

    for model in (ProcessParameter, DefectAnnotation):
        db.execute(
            delete(model)
            .where(model.document_id == document_id)
            .execution_options(synchronize_session=False)
        )

    # 文献没了，挂在它下面的笔记已无归属，随文献一起删除
    db.execute(
        delete(DocumentNote)
        .where(DocumentNote.document_id == document_id)
        .execution_options(synchronize_session=False)
    )

    # 检索命中属于「检索历史」，不随文献消失，只断开对文献的引用
    db.execute(
        update(SearchHit)
        .where(SearchHit.document_id == document_id)
        .values(document_id=None)
        .execution_options(synchronize_session=False)
    )

    db.execute(
        delete(DocumentChunk)
        .where(DocumentChunk.document_id == document_id)
        .execution_options(synchronize_session=False)
    )

    storage.delete(document.file_key)
    # 图表提取的产物挂在 pdf-images/{document_id}/ 下，不随 file_key 走，
    # 必须单独清一遍。漏了这一步的话，删文献只删 PDF、图表留在磁盘上无限堆积
    # （11-12 实测：抽 6 次存 6 份，删文献后 12 张 png 全部残留）。
    #
    # 这里必须自己接住异常，不能指望 clear_images 内部全包住：
    # 「删文献」是用户的主操作，磁盘清理只是附带。清理失败顶多留几个文件，
    # 但异常冒出去会让用户看到「删不掉」并反复重试。
    try:
        clear_images(document_id)
    except (OSError, SystemExit) as exc:
        logger.warning("清理文献 %s 的图表失败，继续删除：%s", document_id, exc)

    db.delete(document)
    db.commit()


def attach_fulltext(
    db: Session,
    *,
    actor: User,
    document: Document,
    stream,
    filename: str,
    max_bytes: int,
    request=None,
) -> tuple[Document, int, bool]:
    """给已有文献**补挂原文 PDF** 并立即重建分块，返回 (文献, 分块数, 是否替换了旧原文)。

    为什么需要它（数据侧关键缺口）：
    通过 DOI / 链接 / BibTeX 导入的文献只有「元数据 + 摘要」分块（source=metadata），
    用户手里即使有原文 PDF，重新上传也会被判为「重复」而丢弃文件——全文永远进不了检索。
    本函数提供明确的补挂入口，把用户**自己合法持有的原文**接入全文检索。

    约束与如实性：
    - 只接受 PDF：分块取文本时按 PDF 解析（`resolve_document_text`）；
    - **先落盘、抽取失败即清理**：扫描版/无文本层 PDF 返回 422，且不改动文献任何已有状态；
    - 已有原文时替换并删除旧文件，避免孤儿文件堆积；
    - 成功后立即 `build_chunks`，因此全文**当场可被检索**（分块 source=pdf），
      并由调用方写审计（动作 `document.fulltext.attach`）。
    """
    if Path(filename or "").suffix.lower() != FULLTEXT_SUFFIX:
        raise ApiError(415, "UNSUPPORTED_FILE_TYPE", "原文补挂目前只支持 PDF 文件")

    try:
        stored = storage.save_stream(
            stream, filename=filename, owner_id=actor.id, max_bytes=max_bytes
        )
    except storage.FileTooLargeError as exc:
        raise ApiError(413, "FILE_TOO_LARGE", str(exc)) from exc
    except storage.StorageError as exc:
        raise ApiError(500, "STORAGE_ERROR", str(exc)) from exc

    from app.services.metadata.pdf import MetadataExtractionError, extract_pdf_text

    try:
        text = extract_pdf_text(storage.resolve(stored.key))
    except MetadataExtractionError as exc:
        storage.delete(stored.key)
        raise ApiError(422, "PDF_PARSE_FAILED", f"无法解析该 PDF：{exc}") from exc

    if len(text.strip()) < MIN_FULLTEXT_CHARS:
        storage.delete(stored.key)
        raise ApiError(
            422,
            "PDF_NO_TEXT_LAYER",
            "该 PDF 抽不到文本层（可能是扫描版或纯图片），无法用于全文检索；"
            "请改用含文本层的原文，或改为补充摘要",
        )

    from app.services import chunking

    previous_key = document.file_key
    document.file_key = stored.key
    document.file_name = stored.name
    document.file_size = stored.size
    document.file_sha256 = stored.sha256
    db.commit()
    db.refresh(document)

    chunks = chunking.build_chunks(db, document)
    replaced = bool(previous_key and previous_key != stored.key)
    if replaced:
        storage.delete(previous_key)

    logger.info(
        "原文补挂完成：文献=%s 字符数=%s 分块数=%s 替换旧原文=%s",
        document.id,
        len(text),
        chunks,
        replaced,
    )
    return document, chunks, replaced


def merge_documents(db: Session, target: Document, sources: list[Document]) -> Document:
    """把 sources 合并进 target：补全字段、并集标签、接管文件，并迁移从表数据。

    合并不可逆，合并前后的信息（被合并条目的 id 与标题）由接口层写入审计日志以便追溯。

    关键点：合并**必须连同派生数据一起迁移**。早期实现只搬元数据，`db.delete(source)`
    之后 source 的分块仍指向一个已不存在的文献——检索走 `INNER JOIN documents`
    会直接把它们过滤掉，表现就是「合并完，被合并那篇的正文再也搜不到」；
    笔记同理，从界面上永久消失且没有恢复入口。
    """
    for source in sources:
        if source.id == target.id:
            continue
        _absorb(target, source)
        _migrate_children(db, target=target, source=source)
        db.delete(source)
    db.commit()
    db.refresh(target)
    return target


def _migrate_children(db: Session, *, target: Document, source: Document) -> None:
    """把 source 派生的数据迁到 target。

    顺序要求：先迁分块并**保持 chunk.id 不变**，参数与缺陷的 `chunk_id` 才不会悬空；
    再迁参数/缺陷，最后迁笔记与检索命中。
    """
    _migrate_chunks(db, target=target, source=source)

    # 参数唯一键是 (document_id, canonical, char_start, char_end)。
    # 先把 target 已有的键读成一个集合，再逐条判定：重复的直接丢弃，其余改挂。
    # 用集合而不是逐条 SELECT，避免一次合并打出 N 次查询。
    existing_params: set[tuple[str, int, int]] = {
        (row[0], row[1], row[2])
        for row in db.execute(
            select(
                ProcessParameter.canonical,
                ProcessParameter.char_start,
                ProcessParameter.char_end,
            ).where(ProcessParameter.document_id == target.id)
        ).all()
    }
    for row in db.scalars(
        select(ProcessParameter).where(ProcessParameter.document_id == source.id)
    ).all():
        key = (row.canonical, row.char_start, row.char_end)
        if key in existing_params:
            db.delete(row)
            continue
        row.document_id = target.id
        existing_params.add(key)

    # 缺陷唯一键是 (document_id, canonical, char_start)
    existing_defects: set[tuple[str, int]] = {
        (row[0], row[1])
        for row in db.execute(
            select(DefectAnnotation.canonical, DefectAnnotation.char_start).where(
                DefectAnnotation.document_id == target.id
            )
        ).all()
    }
    for row in db.scalars(
        select(DefectAnnotation).where(DefectAnnotation.document_id == source.id)
    ).all():
        key = (row.canonical, row.char_start)
        if key in existing_defects:
            db.delete(row)
            continue
        row.document_id = target.id
        existing_defects.add(key)

    # 笔记与检索命中没有唯一键冲突，直接改挂
    db.execute(
        update(DocumentNote)
        .where(DocumentNote.document_id == source.id)
        .values(document_id=target.id)
        .execution_options(synchronize_session=False)
    )
    db.execute(
        update(SearchHit)
        .where(SearchHit.document_id == source.id)
        .values(document_id=target.id)
        .execution_options(synchronize_session=False)
    )

    # 必须在这里 flush 一次：ORM 的 unit of work 按依赖排序 DELETE，但 Document 与
    # 这些从表之间没有配置 relationship，排序无从推断。不先落地子表变更，删除
    # source 那一行时可能先于「删除重复参数」执行，直接触发外键约束失败。
    db.flush()


def _migrate_chunks(db: Session, *, target: Document, source: Document) -> None:
    """把 source 的分块改挂到 target，并按 target 现有最大序号整体后移。

    已知取舍：`char_start/char_end` 保持原值，仍指向**被合并文献**的坐标，
    因此合并后的「字符 x–y」不再对应 target 自身的正文偏移。之所以可以接受：
    引用高亮用的是片段自身的 `text` 与片内偏移，自洽且不受影响；
    这两个字段仅作定位参考展示。若将来需要精确回溯全文，应在合并时重切分块。
    """
    rows = list(
        db.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == source.id)
            .order_by(DocumentChunk.chunk_index)
        ).all()
    )
    if not rows:
        return

    # 唯一键是 (document_id, chunk_index)：不后移会与 target 自己的分块撞索引。
    # 按「最大序号 + 1」起排，既保持原有相对顺序，也不会与既有块冲突。
    base = db.scalar(
        select(func.max(DocumentChunk.chunk_index)).where(
            DocumentChunk.document_id == target.id
        )
    )
    offset = (base + 1) if base is not None else 0
    for position, row in enumerate(rows):
        row.document_id = target.id
        row.chunk_index = offset + position


def _absorb(target: Document, source: Document) -> None:
    """把 source 的信息并入 target。"""
    target.tags = normalize_tags(list(target.tags or []) + list(source.tags or []))
    target.tags_text = tags_to_text(target.tags)
    target.keywords = normalize_tags(list(target.keywords or []) + list(source.keywords or []))
    if not target.authors:
        target.authors = list(source.authors or [])
    target.abstract = target.abstract or source.abstract
    target.doi = target.doi or source.doi
    target.url = target.url or source.url
    target.venue = target.venue or source.venue
    target.year = target.year or source.year
    target.is_starred = bool(target.is_starred or source.is_starred)

    # 目标没有原文文件时采用来源文件，并解除来源对该文件的引用（避免被删除）
    if not target.file_key and source.file_key:
        target.file_key = source.file_key
        target.file_name = source.file_name
        target.file_size = source.file_size
        target.file_sha256 = source.file_sha256
        source.file_key = None
    storage.delete(source.file_key)
