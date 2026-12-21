"""文献库接口（FR2.1 上传与元数据抽取 / FR2.2 整理与去重 / FR2.4 可见性）。

合规说明：
- DOI 元数据仅通过 Crossref 官方 API 获取；
- 链接只做结构解析（识别 DOI / arXiv 编号），**不抓取网页内容**；
- 无法自动获取足够元数据时返回明确错误，要求用户手工补全，绝不编造。
"""

import logging
import mimetypes
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, Response
from sqlalchemy import false, func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.schemas.project import (
    BatchProjectAssignment,
    BatchProjectRequest,
    BatchProjectResult,
    ProjectCreate,
    ProjectList,
    ProjectPublic,
    ProjectUpdate,
)
from app.services import project as project_service
from app.services.sources import refetch
from app.db.session import get_db
from app.models.attachment import AttachmentKind, DocumentAttachment
from app.models.audit import AuditAction, AuditResult
from app.models.collection import CollectionDocument
from app.models.document import Document, DocumentSource, DocumentVisibility
from app.models.user import User
from app.schemas.citation import (
    CitationExpandRequest,
    CitationExpandResult,
    CitationExportRequest,
    CitationImportFailure,
    CitationImportRequest,
    CitationImportResult,
)
from app.schemas.document import (
    MAX_YEAR,
    MIN_YEAR,
    AttachmentList,
    AttachmentPublic,
    DocumentFulltextResult,
    DocumentImportRequest,
    DocumentPage,
    DocumentPublic,
    OcrResultOut,
    DocumentUpdate,
    DossierExportRequest,
    DuplicateCandidate,
    DuplicateEvidence,
    DuplicateGroup,
    DuplicateInfo,
    DuplicateScanResponse,
    ImportResult,
    MergeRequest,
    MergeResult,
    SuggestionItem,
    SuggestionList,
)
from app.schemas.note import NoteCreate, NoteFromMessage, NotePublic, NoteUpdate, NoteWithDoc
from app.schemas.topic import TopicClusterResult
from app.schemas.trends import TrendRadar
from app.services import (
    citation_format,
    collection as collection_service,
    dedup_scan,
    document_sort,
    dossier_export,
    citation_graph,
    library,
    notes,
    rag,
    storage,
    topic_cluster,
    trends as trends_service,
)
from app.services.audit import record_audit
from app.services.metadata import (
    decode_import_bytes,
    looks_like_ris,
    parse_ris,
    MetadataExtractionError,
    MetadataFetchError,
    PaperMetadata,
    build_dedup_key,
    extract_pdf_metadata,
    fetch_doi_metadata,
    normalize_doi,
    parse_bibtex,
    parse_link_metadata,
    title_key,
)
from app.services.metadata.dedup import (
    TITLE_OVERLAP_THRESHOLD,
    list_to_search_text,
    tag_search_pattern,
    tags_to_text,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/library", tags=["文献库"])

MAX_PDF_BYTES = 50 * 1024 * 1024
MAX_TEXT_BYTES = 5 * 1024 * 1024

PDF_SUFFIXES = {".pdf"}
TEXT_SUFFIXES = {".bib", ".bibtex", ".txt", ".ris"}

# 这些字段被人工改过，说明元数据已由人核对，可清掉「待人工复核」标记
REVIEWED_FIELDS = {"title", "authors", "year", "venue", "doi"}


def _duplicate_dto(db: Session, hit: library.DuplicateHit, requester: User) -> DuplicateInfo:
    """把重复命中转换为对外 DTO（不暴露他人邮箱）。

    指纹匹配可能命中他人的私有文献（判重不受可见性限制，见
    `library.find_possible_duplicates`）。这种情况下连归属人也不给 ——
    「库里已有同一份文件」是请求者本来就该知道的，「存在某人私有库里」不是。
    """
    owner = db.get(User, hit.document.owner_id)
    display_name = None
    if owner is not None and hit.visible:
        display_name = owner.full_name or owner.username
    return DuplicateInfo(
        id=hit.document.id,
        title=hit.document.title,
        year=hit.document.year,
        reason=hit.reason,
        score=hit.score,
        owner_display_name=display_name,
        is_owned_by_requester=hit.document.owner_id == requester.id,
    )


def _persist_candidates(
    db: Session,
    *,
    requester: User,
    candidates: list[tuple[PaperMetadata, str]],
    visibility: DocumentVisibility,
    tags: list[str],
    request: Request,
    stored_file: storage.StoredFile | None = None,
    project_id: uuid.UUID | None = None,
) -> ImportResult:
    """把候选元数据落库：自动去重（跳过并显式回报），并提示跨用户疑似重复。

    `project_id` 传了就在落库后直接归属；归属校验也在这里做（三处调用共用），
    避免每个端点各写一遍。
    """
    if project_id is not None:
        # 先验方向再落库（2026-12-21 终验补）：原来先 commit 文献、后校验方向 ——
        # 方向不存在/越权时接口报 404，可文献其实已经建出来了（实测残留 1 篇孤儿：
        # 导入响应 404 但库 +1；用户重试还会被判成重复）。
        project_service._get_assignable(db, requester, project_id)

    created: list[Document] = []
    duplicates: list[DuplicateInfo] = []
    possible: list[DuplicateInfo] = []
    possible_ids: set[uuid.UUID] = set()

    for index, (metadata, source_type) in enumerate(candidates):
        file_fields: dict = {}
        if stored_file is not None and index == 0:
            file_fields = {
                "file_key": stored_file.key,
                "file_name": stored_file.name,
                "file_size": stored_file.size,
                "file_sha256": stored_file.sha256,
            }

        dedup_key = build_dedup_key(
            doi=normalize_doi(metadata.doi), title=metadata.title, year=metadata.year
        )
        hit = library.find_owned_duplicate(
            db,
            owner_id=requester.id,
            dedup_key=dedup_key,
            file_sha256=file_fields.get("file_sha256"),
        )
        if hit is not None:
            duplicates.append(_duplicate_dto(db, hit, requester))
            continue

        for possible_hit in library.find_possible_duplicates(
            db,
            requester=requester,
            metadata=metadata,
            file_sha256=file_fields.get("file_sha256"),
        ):
            if possible_hit.document.id not in possible_ids:
                possible_ids.add(possible_hit.document.id)
                possible.append(_duplicate_dto(db, possible_hit, requester))

        created.append(
            library.build_document(
                owner=requester,
                metadata=metadata,
                source_type=source_type,
                visibility=visibility.value,
                tags=tags,
                # 来源渠道（B3-8）：上传的 PDF 记 pdf，BibTeX 记 bibtex，
                # 其余（DOI/链接/手工）记 source_type 本身 —— 那条路径没有更细的渠道信息，
                # 记一个「未知」不如记录入方式，至少能回答「这批是哪来的」
                source=source_type,
                **file_fields,
            )
        )

    for document in created:
        db.add(document)
    db.commit()

    # 上传型文献同步落一行 fulltext 附件（B3-5）：附件表要是完整的清单，
    # 否则「上传的 PDF」在附件列表里看不到，而阅读器又能打开它。
    if stored_file is not None and created:
        for document in created:
            if document.file_key == stored_file.key:
                db.add(
                    DocumentAttachment(
                        document_id=document.id,
                        kind=AttachmentKind.fulltext,
                        file_key=stored_file.key,
                        filename=stored_file.name,
                        size=stored_file.size,
                        content_type="application/pdf",
                        uploaded_by=requester.id,
                    )
                )
        db.commit()

    for document in created:
        db.refresh(document)
        record_audit(
            db,
            action=AuditAction.document_create,
            actor=requester,
            target_type="document",
            target_id=document.id,
            detail={
                "title": document.title,
                "source_type": document.source_type,
                "visibility": document.visibility,
                "confidence": document.metadata_confidence,
            },
            request=request,
        )

    # 落库后立即建分块：不建的话这批文献在检索里完全不存在。
    # 元数据导入唯一可检索的内容就是摘要，PDF 上传则是全文——两条路径都需要这一步，
    # 否则「导入成功但提问时检索不到该文献」，与 `attach_fulltext` / 命中导入的行为也不一致。
    # ensure_chunks 幂等：已有分块的文献会被跳过，不会重复切分。
    if created:
        rag.ensure_chunks(db, created)

    # 导入即归属（2026-11-22）：方向已在函数开头校验过（2026-12-21 起按「同校可见」，
    # 且改为「先验后落库」）—— 这里只写入归属
    if created and project_id is not None:
        for document in created:
            document.project_id = project_id
        db.commit()

    parts = [f"成功录入 {len(created)} 篇文献"]
    if duplicates:
        parts.append(f"自动跳过重复 {len(duplicates)} 篇")
    if possible:
        parts.append(f"发现疑似重复 {len(possible)} 篇，可在列表中手动合并")

    return ImportResult(
        created=[DocumentPublic.model_validate(item) for item in created],
        duplicates=duplicates,
        possible_duplicates=possible,
        message="；".join(parts),
    )


@router.post(
    "/documents/upload",
    response_model=ImportResult,
    status_code=status.HTTP_201_CREATED,
    summary="上传 PDF 或 BibTeX 文件",
)
def upload_document(
    request: Request,
    file: Annotated[UploadFile, File(description="PDF（≤50MB）或 BibTeX 文件（≤5MB）")],
    visibility: Annotated[DocumentVisibility, Form()] = DocumentVisibility.private,
    tags: Annotated[str, Form(description="标签，英文逗号分隔")] = "",
    project_id: Annotated[uuid.UUID | None, Form(description="归属的研究方向 UUID，可空")] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ImportResult:
    """上传原文并自动抽取元数据。

    - PDF：流式落盘后从首页文本启发式推断标题/年份/DOI，置信度偏低，前端会提示人工复核；
    - BibTeX：解析全部条目批量录入（半结构化，置信度较高）。
    """
    filename = file.filename or "未命名文件"
    suffix = Path(filename).suffix.lower()
    if suffix not in PDF_SUFFIXES | TEXT_SUFFIXES:
        raise ApiError(
             415,
            "UNSUPPORTED_FILE_TYPE",
            "仅支持 PDF 或题录文件（.bib/.bibtex/.ris/.txt）",
        )

    tag_list = [item for item in tags.split(",") if item.strip()]

    if suffix in TEXT_SUFFIXES:
        raw = file.file.read(MAX_TEXT_BYTES + 1)
        if len(raw) > MAX_TEXT_BYTES:
            raise ApiError(413, "FILE_TOO_LARGE", "文本文件超过 5 MB 限制")
        # 编码与格式都**按内容判断**，不只看后缀（B3-7）：
        # - 编码：知网导出的 .ris 在中文 Windows 上常是 GBK，直接 decode("utf-8")
        #   会把标题全变成替换字符，而文件本身是好的；
        # - 格式：用户把 RIS 存成 .txt（或反过来）是常见操作，
        #   按后缀硬分派会给出「未能解析出任何条目」这种误导性报错。
        text = decode_import_bytes(raw)
        if looks_like_ris(text):
            parsed = parse_ris(text)
            source = DocumentSource.ris.value
            format_name = "RIS"
        else:
            parsed = parse_bibtex(text)
            source = DocumentSource.bibtex.value
            format_name = "BibTeX"
        if not parsed:
            raise ApiError(
                422,
                "METADATA_INSUFFICIENT",
                f"未能从该文件中解析出任何{format_name}条目，请检查格式或改用手工录入",
            )
        return _persist_candidates(
            db,
            requester=current_user,
            candidates=[(item, source) for item in parsed],
            visibility=visibility,
            tags=tag_list,
            request=request,
            project_id=project_id,
        )

    # PDF：流式落盘，避免大文件整体驻留内存
    try:
        stored = storage.save_stream(
            file.file,
            filename=filename,
            owner_id=current_user.id,
            max_bytes=MAX_PDF_BYTES,
        )
    except storage.FileTooLargeError as exc:
        raise ApiError(413, "FILE_TOO_LARGE", str(exc)) from exc
    except storage.StorageError as exc:
        raise ApiError(500, "STORAGE_ERROR", str(exc)) from exc

    try:
        metadata = extract_pdf_metadata(storage.resolve(stored.key))
    except MetadataExtractionError as exc:
        storage.delete(stored.key)
        raise ApiError(422, "METADATA_EXTRACTION_FAILED", str(exc)) from exc

    if metadata.is_insufficient:
        # ## 扫描版不再直接拒收（B3-29，2026-12-08）
        #
        # 原来是：抽不到元数据 → 删文件 → 422「请改用含文本层的原文」。
        # 但用户手里就是一篇扫描的学位论文，他做不到。
        #
        # 现在分两种情况：
        #   · **无文字层**（扫描版）→ 接受文件，标题用文件名，标 `needs_ocr`
        #   · **有文字层但认不出标题**（如纯公式页、乱码）→ 仍然 422
        #     （这种文件是坏了，存进来也没用；且保持既有契约，3 处测试不受影响）
        #
        # 「无文字层」用与 `adopt_stored_fulltext` 同一个判据（`MIN_FULLTEXT_CHARS`），
        # 否则会出现「上传说能 OCR、补挂原文说没文本层」这种自相矛盾。
        if not _has_text_layer(storage.resolve(stored.key)):
            return _persist_scanned_pdf(
                db,
                requester=current_user,
                stored=stored,
                filename=filename,
                visibility=visibility,
                tags=tag_list,
                request=request,
                project_id=project_id,
            )

        storage.delete(stored.key)
        raise ApiError(
            422,
            "METADATA_INSUFFICIENT",
            "无法从该 PDF 中自动识别标题，请改用「手工录入」并填写标题后上传元数据",
        )

    result = _persist_candidates(
        db,
        requester=current_user,
        candidates=[(metadata, DocumentSource.pdf.value)],
        visibility=visibility,
        tags=tag_list,
        request=request,
        stored_file=stored,
        project_id=project_id,
    )
    if not result.created:
        # 判重命中（B3-9）。**不要无脑删文件**：最常见的场景是「先导了元数据、
        # 过两天把同一篇的 PDF 拖进来」—— 用户想要的是「补上原文」，
        # 而不是「文件被扔掉，只回一句『已跳过重复』」。
        note = _adopt_fulltext_for_duplicate(
            db, request=request, requester=current_user, stored=stored, result=result
        )
        if note is None:
            # 真正的多余文件（命中方已有原文 / 命中别人的文献），才清理
            storage.delete(stored.key)
        else:
            result = result.model_copy(update={"message": f"{result.message}；{note}"})
    return result


def _has_text_layer(path: Path) -> bool:
    """这份 PDF 有没有文字层（不是扫描版）。

    ## 判据与 `adopt_stored_fulltext` 一致

    都用 `MIN_FULLTEXT_CHARS`（200 字）。为什么不各用各的阈值：
    两处判据不一致时会出现**自相矛盾的界面** ——
    上传时按 300 字算「有文字层」收进来了，补挂原文时按 200 字又
    「没文本层」，用户会以为是随机的。

    ## 抽不出来也算「没有文字层」

    `MetadataExtractionError`（加密、损坏）在这里**返回 False**，
    让调用方走「接受文件 + 待识别」的分支。理由：
    - 加密 PDF 确实是「读不出文本」，与扫描版对用户是同一回事（打不开全文）；
    - 存进来至少能下载，比直接删掉好。
    真正的「文件坏了」会在 OCR 那一步报明确错误。
    """
    from app.services.metadata.pdf import MetadataExtractionError, extract_pdf_text

    try:
        text = extract_pdf_text(path)
    except MetadataExtractionError:
        return False

    return len(text.strip()) >= library.MIN_FULLTEXT_CHARS


def _persist_scanned_pdf(
    db: Session,
    *,
    requester: User,
    stored: storage.StoredFile,
    filename: str,
    visibility: DocumentVisibility,
    tags: list[str],
    request: Request,
    project_id: uuid.UUID | None = None,
) -> ImportResult:
    """把扫描版 PDF 落成一条「待 OCR」的文献（B3-29）。

    ## 与正常上传的三处不同

    1. **标题取文件名**（去后缀），因为抽不到元数据；
       文件名常是 `扫描件001.pdf` 这类，但那是用户自己的命名，比「未命名文献」有用。
    2. `needs_ocr=True` + `ocr_status="pending"`：界面据此显示「OCR 识别」按钮。
    3. **不建分块**：没有文本可切。前端会看到 `needs_ocr` 为真、检索不到内容 ——
       这是如实状态，不是缺陷。

    ## 为什么仍然走判重

    同一篇扫描件重复上传不该建两条。用 `file_sha256` 判重（元数据判重靠
    `dedup_key`，而这里没有 DOI/标题可算）。
    """
    if project_id is not None:
        # 同 `_persist_import`：先验方向再落库（2026-12-21 终验补）
        project_service._get_assignable(db, requester, project_id)

    # 同一用户传同一个文件：返回「已存在」，把文件删掉
    existing = db.scalars(
        select(Document).where(
            Document.owner_id == requester.id,
            Document.file_sha256 == stored.sha256,
            Document.deleted_at.is_(None),
        )
    ).first()
    if existing is not None:
        storage.delete(stored.key)
        return ImportResult(
            created=[],
            duplicates=[
                DuplicateInfo(
                    id=existing.id,
                    title=existing.title,
                    year=existing.year,
                    reason="file_sha256",
                    score=1.0,
                    owner_display_name=None,
                    is_owned_by_requester=True,
                )
            ],
            possible_duplicates=[],
            message="同一份扫描件已上传过",
        )

    # 标题取文件名去后缀；`_persist_candidates` 那套 `build_document` 要 PaperMetadata，
    # 而这里没有任何元数据可填 —— 直接构造，避免为「只有标题」的情况伪造一个假 metadata。
    stem = Path(filename).stem.strip() or "未命名扫描件"
    document = Document(
        title=stem[:512],
        authors=[],
        authors_text="",
        keywords=[],
        keywords_text="",
        tags=tags,
        tags_text=tags_to_text(tags),
        owner_id=requester.id,
        visibility=visibility.value,
        source_type=DocumentSource.pdf.value,
        source=DocumentSource.pdf.value,
        file_key=stored.key,
        file_name=stored.name,
        file_size=stored.size,
        file_sha256=stored.sha256,
        # 元数据置信度 0：明确表示「这些字段不是抽出来的」
        metadata_confidence=0.0,
        needs_ocr=True,
        ocr_status="pending",
    )
    # `title_key` / `dedup_key` 必须自己算：绕过了 `build_document`，
    # 而这两个字段是 NOT NULL（`uq_documents_owner_dedup` 唯一索引也依赖前者）。
    # 用与 `build_document` 完全相同的函数，避免两处归一化规则不一致 ——
    # 那会让「同一篇文献」在上传路径与导入路径算出不同的键，判重失效。
    document.dedup_key = library.build_dedup_key(doi=None, title=stem, year=None)
    document.title_key = library.title_key(stem)
    db.add(document)
    db.commit()
    db.refresh(document)

    # 附件表也要有一行（B3-5）：否则「上传的 PDF」在附件列表里看不到，
    # 而阅读器又能打开它 —— 那种自相矛盾是 B3-5 明确要消除的。
    db.add(
        DocumentAttachment(
            document_id=document.id,
            kind=AttachmentKind.fulltext_scan,
            file_key=stored.key,
            filename=stored.name,
            size=stored.size,
            content_type="application/pdf",
            uploaded_by=requester.id,
        )
    )
    db.commit()

    record_audit(
        db,
        action=AuditAction.document_create,
        actor=requester,
        target_type="document",
        target_id=document.id,
        detail={
            "title": document.title,
            "source_type": document.source_type,
            "visibility": document.visibility,
            "needs_ocr": True,
        },
        request=request,
    )

    if project_id is not None:
        document.project_id = project_id
        db.commit()
        db.refresh(document)

    return ImportResult(
        created=[DocumentPublic.model_validate(document)],
        duplicates=[],
        possible_duplicates=[],
        message=(
            "这是扫描版 PDF（无文字层），已保存并标记为待识别。"
            "点「OCR 识别」后即可参与全文检索"
        ),
    )


def _adopt_fulltext_for_duplicate(
    db: Session,
    *,
    request: Request,
    requester: User,
    stored: storage.StoredFile,
    result: ImportResult,
) -> str | None:
    """上传 PDF 被判重时，把文件挂到命中的那篇文献上（B3-9）。

    返回 `None` 表示「这份文件用不上」（调用方应当删掉），
    返回字符串是追加给用户的说明。

    ## 四种走向

    | 命中的那篇 | 处理 |
    |---|---|
    | 自己的、没有原文 | **挂成原文**（抽全文 + 重建分块），不新增记录 |
    | 自己的、抽不到文本层 | **降级挂成附件** `fulltext_scan`，不丢文件、不参与检索 |
    | 自己的、已有原文 | 不处理，删掉这份多余文件 |
    | 别人的（跨用户指纹命中） | 不处理 —— 不能借这条路径改他人文献 |

    ## 为什么抽不到文本层也要留着

    用户拖进来的多半就是他自己论文的扫描版。回一句「已跳过重复」然后把文件丢掉，
    等于「你传的东西我们不要也没法给你」；而挂成附件至少他能下载、能对着读。
    """
    if not result.duplicates:
        return None
    duplicate = result.duplicates[0]
    document = db.get(Document, duplicate.id)
    if document is None or document.owner_id != requester.id:
        return None
    if document.file_key:
        return None

    try:
        _, chunks, _ = library.adopt_stored_fulltext(
            db,
            actor=requester,
            document=document,
            stored=stored,
            # 失败时**不要**删文件：下面还要把它降级挂成附件
            keep_file_on_fail=True,
        )
    except ApiError as exc:
        if exc.code not in ("PDF_NO_TEXT_LAYER", "PDF_PARSE_FAILED"):
            raise
        library.add_attachment_from_stored(
            db,
            actor=requester,
            document=document,
            stored=stored,
            kind="fulltext_scan",
            content_type="application/pdf",
        )
        record_audit(
            db,
            action=AuditAction.document_attachment_add,
            actor=requester,
            target_type="document",
            target_id=document.id,
            detail={"reason": "duplicate_upload_no_text_layer", "filename": stored.name},
            request=request,
        )
        return (
            "这篇文献已存在，但这份 PDF 抽不到文本层（可能是扫描版），"
            "已作为附件保存，不参与全文检索"
        )

    record_audit(
        db,
        action=AuditAction.document_fulltext_attach,
        actor=requester,
        target_type="document",
        target_id=document.id,
        detail={"reason": "duplicate_upload", "chunks": chunks, "filename": stored.name},
        request=request,
    )
    return (
        f"这篇文献已存在，已把这次上传的 PDF 挂成原文并建立全文索引（{chunks} 个分块），"
        "没有新增重复记录"
    )


@router.post(
    "/documents/{document_id}/fulltext",
    response_model=DocumentFulltextResult,
    summary="给已有文献补挂原文 PDF（全文检索用）",
)
def attach_document_fulltext(
    request: Request,
    document_id: uuid.UUID,
    file: Annotated[UploadFile, File(description="原文 PDF（≤50MB，需含文本层）")],
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentFulltextResult:
    """给「只有元数据」的文献补挂原文，抽取全文并**立即重建分块**，使全文当场可检索。

    典型场景：文献通过 DOI/链接/BibTeX 导入（只有题录+摘要），之后拿到了原文 PDF。
    直接重新上传会被判为重复并丢弃文件，因此提供这个专门的补挂入口。

    - 权限：仅上传者本人或管理员（他人文献 403；不可见文献 404）；
    - 失败即回滚：扫描版/损坏 PDF 返回 422，**不改动文献已有状态**、不留残留文件；
    - 已有原文时替换并清理旧文件；写审计 `document.fulltext.attach`。
    """
    document = library.get_modifiable(db, current_user, document_id)
    try:
        updated, chunks, replaced = library.attach_fulltext(
            db,
            actor=current_user,
            document=document,
            stream=file.file,
            filename=file.filename or "原文.pdf",
            max_bytes=MAX_PDF_BYTES,
        )
    except ApiError as exc:
        record_audit(
            db,
            action=AuditAction.document_fulltext_attach,
            result=AuditResult.failure,
            actor=current_user,
            target_type="document",
            target_id=document_id,
            reason=f"{exc.code}: {exc.message}",
            request=request,
        )
        raise

    record_audit(
        db,
        action=AuditAction.document_fulltext_attach,
        result=AuditResult.success,
        actor=current_user,
        target_type="document",
        target_id=updated.id,
        detail={"chunks": chunks, "replaced": replaced, "file_name": updated.file_name},
        request=request,
    )
    return DocumentFulltextResult(
        document=DocumentPublic.model_validate(updated), chunks=chunks, replaced=replaced
    )


# ---------------------------------------------------------------------------
# 附件（B3-5）
# ---------------------------------------------------------------------------


@router.get(
    "/documents/{document_id}/attachments",
    response_model=AttachmentList,
    summary="文献附件清单",
)
def list_document_attachments(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AttachmentList:
    """列出这篇文献的全部附件（含原文）。

    `has_fulltext` 由后端算：前端不要自己从 `items` 里推 —— 推错的表现是
    「打开了原文按钮，点下去 404」。
    """
    document = library.get_visible(db, current_user, document_id)
    rows = library.list_attachments(db, document)
    return AttachmentList(
        document_id=document.id,
        items=[AttachmentPublic.model_validate(row) for row in rows],
        has_fulltext=bool(document.file_key)
        or any(row.kind == AttachmentKind.fulltext for row in rows),
    )


@router.post(
    "/documents/{document_id}/ocr",
    response_model=OcrResultOut,
    summary="对扫描版原文做 OCR 识别并写回分块（B3-29）",
)
def ocr_document(
    request: Request,
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OcrResultOut:
    """逐页识别扫描版 PDF，成功后重建分块（`source='ocr'`），全文当场可检索。

    ## 三种失败与各自的码

    | 情况 | 码 | 用户该做什么 |
    |---|---|---|
    | 这篇没有原文文件 | 409 `NO_FULLTEXT` | 先上传原文 |
    | 原文其实有文字层 | 409 `TEXT_LAYER_PRESENT` | 不用 OCR，直接重建分块 |
    | OCR 引擎没装 | 503 `OCR_UNAVAILABLE` | 按返回的 `how_to_fix` 装依赖 |

    **已有文字层时拒绝而不是照做**：OCR 的准确率必然低于文本层，
    对一份能直接抽文本的 PDF 跑 OCR 是纯降级 —— 而且很慢（60 页要 1 分钟）。
    这种情况应该调 `reindex` 而不是 OCR。

    ## 为什么是同步接口

    识别 60 页约 40–70 秒，超过多数反向代理的默认超时（60s）。
    但改成异步要接 job 表 + 前端轮询，而 B3-29 的验收只要求「能识别出来」。
    这里用 `MAX_OCR_PAGES=60` 卡住上限，让最坏情况落在 60 秒内；
    更长的文档返回 `truncated=true`，用户可分批处理。

    ## 幂等

    重复调用会重新识别并**重建**分块（不是追加）。所以「第一次识别失败、
    第二次成功」不会留下两套分块；也不会因为重复调用把分块翻倍。
    """
    from app.services import chunking, ocr, storage

    document = library.get_modifiable(db, current_user, document_id)

    if not document.file_key:
        raise ApiError(
            409,
            "NO_FULLTEXT",
            "这篇文献还没有原文文件，请先上传 PDF",
        )

    path = storage.resolve(document.file_key)

    # 已有文字层 → 不该走 OCR。见 docstring 的「已有文字层时拒绝」。
    if _has_text_layer(path):
        raise ApiError(
            409,
            "TEXT_LAYER_PRESENT",
            "这份 PDF 有文字层，不需要 OCR。请改用「重建索引」",
        )

    if not ocr.is_available():
        raise ApiError(
            503,
            "OCR_UNAVAILABLE",
            "OCR 引擎未安装，无法识别扫描版。安装后重试："
            "pip install rapidocr-onnxruntime（约 120MB，含中文模型）",
        )

    # 标记为「进行中」：用户重复点按钮时能看到状态，也方便排查卡住的情况
    document.ocr_status = "running"
    db.commit()

    try:
        result = ocr.recognize_pdf(path, max_pages=ocr.MAX_OCR_PAGES)
    except ocr.OcrUnavailable as exc:
        document.ocr_status = "failed"
        db.commit()
        raise ApiError(503, "OCR_UNAVAILABLE", str(exc)) from exc
    except ValueError as exc:
        # PDF 打不开（损坏/加密）
        document.ocr_status = "failed"
        db.commit()
        record_audit(
            db,
            action=AuditAction.document_ocr,
            result=AuditResult.failure,
            actor=current_user,
            target_type="document",
            target_id=document.id,
            detail={"reason": "open_failed", "error": str(exc)[:200]},
            request=request,
        )
        raise ApiError(422, "PDF_PARSE_FAILED", f"无法读取该 PDF：{exc}") from exc

    if result.pages_ok == 0:
        # 一页都没认出来：不要写空分块，否则「重建成功、分块 0」比「失败」更难诊断
        document.ocr_status = "failed"
        db.commit()
        record_audit(
            db,
            action=AuditAction.document_ocr,
            result=AuditResult.failure,
            actor=current_user,
            target_type="document",
            target_id=document.id,
            detail={"reason": "no_text_recognized", "pages_total": result.pages_total},
            request=request,
        )
        raise ApiError(
            422,
            "OCR_NO_TEXT",
            f"识别了 {result.pages_total} 页但没认出任何文字。"
            "可能是纯插图页、分辨率过低或扫描质量太差",
        )

    # `source="ocr"` 必须显式传：否则识别出的文本会被记成 `manual`，
    # 与「用户手输」混在一起，分块来源统计就失真了。
    chunks = chunking.build_chunks(db, document, text=result.text, source="ocr")

    document.needs_ocr = False
    document.ocr_status = "done"
    db.commit()
    db.refresh(document)

    # 附件行的 kind 从 `fulltext_scan` 改成 `fulltext`：
    # 识别后它已经是「可检索的原文」，继续叫 scan 会让后续按 kind 的统计
    # （「有多少篇能检索全文」）把它漏掉。
    db.query(DocumentAttachment).filter(
        DocumentAttachment.document_id == document.id,
        DocumentAttachment.kind == AttachmentKind.fulltext_scan,
    ).update({"kind": AttachmentKind.fulltext})
    db.commit()

    record_audit(
        db,
        action=AuditAction.document_ocr,
        actor=current_user,
        target_type="document",
        target_id=document.id,
        detail={
            "pages_total": result.pages_total,
            "pages_ok": result.pages_ok,
            "pages_failed": result.pages_failed[:20],
            "chunks": chunks,
            "truncated": result.truncated,
        },
        request=request,
    )

    warnings = list(result.warnings)
    if chunks == 0:
        warnings.append(
            "识别出的文本不足以切块（可能只有零散字符），这篇暂时检索不到内容。"
        )

    return OcrResultOut(
        document=DocumentPublic.model_validate(document),
        chunks=chunks,
        pages_total=result.pages_total,
        pages_ok=result.pages_ok,
        pages_failed=result.pages_failed,
        truncated=result.truncated,
        remaining_pages=result.remaining_pages,
        warnings=warnings,
    )


@router.post(
    "/documents/{document_id}/attachments",
    response_model=AttachmentPublic,
    status_code=status.HTTP_201_CREATED,
    summary="给文献挂一个附件（补充材料 / 数据集 / 录用函）",
)
def upload_document_attachment(
    request: Request,
    document_id: uuid.UUID,
    file: Annotated[UploadFile, File(description="附件文件（≤50MB）")],
    kind: Annotated[str, Form(description="附件类型：supplement/dataset/letter/note/other")] = "other",
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AttachmentPublic:
    """挂附件。**不重建分块**。

    想把 PDF 变成「可全文检索的原文」请用 `POST /documents/{id}/fulltext`
    —— 那个会抽文本、重建分块。走这个接口传 `kind=fulltext` 只会在清单里
    多一行，检索里仍然没有正文，而且不会有任何提示。这是两个不同的意图，
    分开两个接口比在一个接口里按 kind 分叉更不容易搞错。
    """
    document = library.get_modifiable(db, current_user, document_id)
    filename = file.filename or "附件"
    try:
        row = library.add_attachment(
            db,
            actor=current_user,
            document=document,
            stream=file.file,
            filename=filename,
            kind=kind,
            max_bytes=MAX_PDF_BYTES,
        )
    except ApiError as exc:
        record_audit(
            db,
            action=AuditAction.document_attachment_add,
            result=AuditResult.failure,
            actor=current_user,
            target_type="document",
            target_id=document_id,
            reason=f"{exc.code}: {exc.message}",
            request=request,
        )
        raise

    record_audit(
        db,
        action=AuditAction.document_attachment_add,
        actor=current_user,
        target_type="document",
        target_id=document.id,
        detail={"attachment": str(row.id), "kind": row.kind, "filename": row.filename},
        request=request,
    )
    return AttachmentPublic.model_validate(row)


@router.delete(
    "/documents/{document_id}/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除一个附件（原文除外）",
)
def delete_document_attachment(
    request: Request,
    document_id: uuid.UUID,
    attachment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """删附件并清理磁盘文件。**原文（kind=fulltext）不许从这里删** —— 会自相矛盾。"""
    document = library.get_modifiable(db, current_user, document_id)
    removed = library.delete_attachment(
        db, document=document, attachment_id=attachment_id
    )
    if not removed:
        raise ApiError(404, "ATTACHMENT_NOT_FOUND", "附件不存在")
    record_audit(
        db,
        action=AuditAction.document_attachment_delete,
        actor=current_user,
        target_type="document",
        target_id=document.id,
        detail={"attachment": str(attachment_id)},
        request=request,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/attachments/{attachment_id}/file",
    summary="读取附件文件（下载）",
    response_class=FileResponse,
)
def get_attachment_file(
    attachment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """按可见范围读取附件文件流。

    `Content-Disposition: attachment` + `nosniff`：附件可能是任意类型
    （zip / csv / 图片），内联返回等于给自己开一个存储型 XSS 的口子
    （计划表 B5-21 的同一条口径）。
    """
    row = db.get(DocumentAttachment, attachment_id)
    if row is None:
        raise ApiError(404, "ATTACHMENT_NOT_FOUND", "附件不存在")
    document = library.get_visible(db, current_user, row.document_id)
    path = storage.resolve(row.file_key)
    if not path.is_file():
        raise ApiError(404, "FILE_NOT_AVAILABLE", "附件文件缺失，可能已被清理")
    # 用**原始文件名**（用户认得它），但要先剥掉路径成分：
    # 上传时的 filename 由客户端给，可能含 `../` 或 `\`，直接塞进 header
    # 既会乱码也可能被解释成路径。
    #
    # 第一版写成 `path.name` 是错的：那是存储层的随机 hex 键，
    # 用户下载到的是 `b788935d….pdf`，认不出是哪个文件（实测发现）。
    safe_name = Path(row.filename or path.name).name or path.name
    disposition = f"attachment; filename*=UTF-8''{quote(safe_name)}"
    return FileResponse(
        path,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": disposition,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/documents/import",
    response_model=ImportResult,
    status_code=status.HTTP_201_CREATED,
    summary="按 DOI / 链接 / BibTeX 文本 / 手工录入导入文献",
)
def import_documents(
    payload: DocumentImportRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ImportResult:
    """导入文献。重复条目会被自动跳过并在结果中显式列出。"""
    candidates: list[tuple[PaperMetadata, str]] = []

    if payload.source_type == DocumentSource.manual:
        if not payload.items:
            raise ApiError(422, "METADATA_INSUFFICIENT", "手工录入时 items 不能为空")
        for item in payload.items:
            candidates.append(
                (
                    PaperMetadata(
                        title=item.title,
                        authors=list(item.authors),
                        year=item.year,
                        venue=item.venue,
                        doi=item.doi,
                        abstract=item.abstract,
                        keywords=list(item.keywords),
                        url=item.url,
                        confidence=1.0,
                    ).cleaned(),
                    DocumentSource.manual.value,
                )
            )

    elif payload.source_type == DocumentSource.bibtex:
        if not payload.value or not payload.value.strip():
            raise ApiError(422, "METADATA_INSUFFICIENT", "BibTeX 内容不能为空")
        parsed = parse_bibtex(payload.value)
        if not parsed:
            raise ApiError(
                422, "METADATA_INSUFFICIENT", "未能解析出任何 BibTeX 条目，请检查格式"
            )
        candidates = [(item, DocumentSource.bibtex.value) for item in parsed]

    elif payload.source_type == DocumentSource.doi:
        try:
            metadata = fetch_doi_metadata(payload.value or "")
        except MetadataFetchError as exc:
            status_code = 422 if exc.kind in {"invalid", "not_found"} else 502
            raise ApiError(status_code, "METADATA_FETCH_FAILED", str(exc)) from exc
        candidates = [(metadata, DocumentSource.doi.value)]

    else:  # link
        try:
            metadata = parse_link_metadata(payload.value or "")
        except MetadataExtractionError as exc:
            raise ApiError(422, "METADATA_INSUFFICIENT", str(exc)) from exc
        if metadata.doi:
            # 链接中含 DOI 时用官方接口补全，失败则回退为仅保存链接
            try:
                metadata.merge_missing(fetch_doi_metadata(metadata.doi))
            except MetadataFetchError as exc:
                logger.warning("链接中的 DOI 元数据补全失败（保留链接）：%s", exc)
        if metadata.is_insufficient:
            raise ApiError(
                422,
                "METADATA_INSUFFICIENT",
                "无法从该链接自动识别标题（出于合规考虑不抓取网页内容），"
                "请改用手工录入并填写标题",
            )
        candidates = [(metadata, DocumentSource.link.value)]

    if not candidates:
        raise ApiError(422, "METADATA_INSUFFICIENT", "没有可导入的条目")

    return _persist_candidates(
        db,
        requester=current_user,
        candidates=candidates,
        visibility=payload.visibility,
        tags=payload.tags,
        request=request,
        project_id=payload.project_id,
    )


@router.get("/suggest", response_model=SuggestionList, summary="检索框自动补全（B3-11）")
def suggest_documents(
    q: str = Query(default="", max_length=128, description="已输入的关键词（至少 2 个字符）"),
    limit: int = Query(default=8, ge=1, le=20),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SuggestionList:
    """按标题 / 作者给出「补全成哪一篇」。

    ## 这接口不是「第二个搜索」

    列表搜索回答「哪些文献提到了这个词」，一次给一页、带摘要和操作；
    补全只回答「你要找的是哪一篇」，一次给最多 8 条、只有标题和年份。
    两者混用会让下拉变成一个挤着摘要的迷你结果页，反而更难挑。

    ## 少于 2 个字符返回空表而不是 422

    前端在用户敲下第一个字时就会问一次（防抖之后）。那种请求**没有语义**，
    回空表让前端什么都不显示即可；报错会让控制台里堆满 4xx，
    而用户什么都没做错。
    """
    rows = library.suggest_documents(db, current_user, q, limit)
    return SuggestionList(items=[SuggestionItem.model_validate(row) for row in rows])


def _parse_uuid_list(raw: str, *, limit: int = 50) -> list[uuid.UUID]:
    """把逗号分隔的 id 串解析成 UUID 列表。

    **非法项静默跳过**：这批 id 来自图上点选，中间若有一篇被删了，
    用户要的是「看到剩下那些」，而不是整页 422。
    重复项去重；超过 `limit` 只取前 `limit` 个（URL 会先撞长度限制）。
    """
    seen: set[uuid.UUID] = set()
    result: list[uuid.UUID] = []
    for part in raw.split(","):
        text = part.strip()
        if not text:
            continue
        try:
            value = uuid.UUID(text)
        except ValueError:
            continue
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
        if len(result) >= limit:
            break
    return result


@router.get("/documents", response_model=DocumentPage, summary="文献列表（按可见范围过滤）")
def list_documents(
    q: str | None = Query(
        default=None,
        max_length=200,
        description=(
            "关键词。匹配标题 / 作者 / 摘要 / 期刊 / DOI / 原作者关键词，"
            "以及**原文正文**（分块检索，B3-10）"
        ),
    ),
    tag: str | None = Query(default=None, max_length=64, description="按标签精确过滤"),
    starred: bool | None = Query(default=None, description="仅看星标"),
    has_file: bool | None = Query(
        default=None,
        description=(
            "按有无原文过滤：true = 有全文（能进阅读器、能搜正文），"
            "false = 仅摘要（只能看元数据）。不传则不过滤"
        ),
    ),
    year: int | None = Query(default=None, ge=MIN_YEAR, le=MAX_YEAR),
    year_from: int | None = Query(
        default=None,
        ge=MIN_YEAR,
        le=MAX_YEAR,
        description="起始年份：只返回 year >= year_from 的文献（C3「只看近年」）",
    ),
    visibility: DocumentVisibility | None = Query(default=None, description="按可见范围过滤"),
    project_id: str | None = Query(
        default=None,
        description="按研究方向过滤：UUID，或传 none 只看未分类；不传则不过滤",
    ),
    collection_id: str | None = Query(
        default=None,
        description=(
            "按集合过滤（M1-1，2026-12-19）：UUID，只看**直接**在该集合里的文献（不含子集合）。"
            "不存在 / 不是自己的集合 → 404 COLLECTION_NOT_FOUND"
        ),
    ),
    sort: str | None = Query(
        default=None,
        max_length=32,
        description="排序字段：created_at / year / title / venue。非法值按默认顺序（不报错）",
    ),
    order: str | None = Query(
        default=None, max_length=8, description="asc / desc，默认 asc"
    ),
    ids: str | None = Query(
        default=None,
        max_length=2000,
        description=(
            "只看这批文献：逗号分隔的 UUID 列表（最多 50 个）。"
            "用于「查这批文献」（B3-25，从引用网络带过来）。非法 id 忽略"
        ),
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentPage:
    """分页列出当前用户可见的文献。

    ## 排序（B3-2）

    不传 `sort` 时是**原来的默认顺序**（星标优先 + 入库时间倒序），
    保证旧链接 / 旧前端行为不变。传了则按该字段排，NULL 一律排最后，
    并以 `id` 兜底保证分页稳定（细节见 `services/document_sort.py`）。

    ## 关键词范围（B3-10）

    元数据（标题 / 作者 / 摘要 / 期刊 / DOI / 原作者关键词）**加正文**。
    正文命中走 `document_chunks` 的 `EXISTS`，每篇文献在结果里仍然只出现一行。
    搜索条件在 `library.keyword_condition` 里，含通配符转义。

    ## `ids`：只看这批（B3-25）

    引用网络里「查这批文献」用它落到文献库。**非法 id 直接忽略而不是 422**：
    这批 id 来自图上点选，中间若有一篇被别人删了，用户要的是「看到剩下那些」，
    而不是整页报错、什么也看不到。上限 50 与引文扩展的候选上限同量级。
    """
    conditions = [library.visible_condition(current_user)]

    if q and q.strip():
        conditions.append(library.keyword_condition(q))
    if tag:
        conditions.append(Document.tags_text.like(tag_search_pattern(tag)))
    if starred is not None:
        conditions.append(Document.is_starred.is_(starred))
    if has_file is not None:
        # 「有全文」的判据 = **`file_key` 非空**，与 `Document.has_file` 属性、
        # 与 `GET /documents/{id}/file` 的读取条件三处保持一致。
        #
        # 为什么不是 `file_name`：读文件时 `storage.resolve(row.file_key)` 要的是
        # `file_key`。只有文件名、没有 key 的文献**点开还是读不到**，
        # 把它算成「有全文」就是骗用户。
        #
        # 2026-12-09 加这个筛选：演示库 202 篇里只有 11 篇有全文，
        # 而「自己的库全文搜索」是问卷第 2 需求（75.0%）——
        # 功能有（B3-10 正文分块检索）、数据不在，用户会认为搜索坏了。
        key = Document.file_key
        conditions.append(key.is_not(None) if has_file else key.is_(None))
    if year is not None:
        conditions.append(Document.year == year)
    if year_from is not None:
        # 「≥」而不是「=」：真实需求是「只看近几年的」，见
        # `schemas/saved_search.py::SavedSearchQuery.year_from` 的注释。
        #
        # `year` 为 NULL 的行**不满足** `>=`（SQL 三值逻辑）—— 这正是想要的：
        # 年份不详的文献不能算进「2024 及以后」。如果用户发现少了那几篇，
        # 说明它的元数据缺年份，该去补，而不是让它混进时间筛选里。
        conditions.append(Document.year >= year_from)
    if visibility is not None:
        conditions.append(Document.visibility == visibility.value)
    if ids:
        wanted = _parse_uuid_list(ids)
        # 全部 id 都非法时不加条件会返回**全库** —— 那是「查这批」最坏的结果：
        # 用户以为筛过了，实际看到的是全部。用 `false()` 让结果明确为空。
        conditions.append(Document.id.in_(wanted) if wanted else false())

    if project_id is not None:
        if project_id.lower() == "none":
            conditions.append(Document.project_id.is_(None))
        else:
            try:
                conditions.append(Document.project_id == uuid.UUID(project_id))
            except ValueError:
                raise ApiError(
                    422, "INVALID_PROJECT_ID", "project_id 必须是 UUID 或 none"
                ) from None

    if collection_id is not None:
        # 按集合过滤（M1-1）：先归属校验（别人的 / 不存在 → 404，不泄露存在性），
        # 再用 EXISTS 子查询限定只返回**直接**在该集合里的文献（不含子集合，Zotero 口径）。
        try:
            target = uuid.UUID(collection_id)
        except ValueError:
            raise ApiError(
                422, "INVALID_COLLECTION_ID", "collection_id 必须是 UUID"
            ) from None
        collection_service._get_owned(db, current_user, target)
        conditions.append(
            Document.id.in_(
                select(CollectionDocument.document_id).where(
                    CollectionDocument.collection_id == target
                )
            )
        )

    total = db.scalar(select(func.count()).select_from(Document).where(*conditions)) or 0
    rows = db.scalars(
        select(Document)
        .where(*conditions)
        .order_by(*document_sort.order_clauses(document_sort.parse_sort(sort, order)))
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return DocumentPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[DocumentPublic.model_validate(row) for row in rows],
    )


@router.get(
    "/trends",
    response_model=TrendRadar,
    summary="趋势雷达：近 N 年 × 方向文献数 + 标题热词迁移（P7）",
)
def library_trends(
    years: int = Query(
        default=trends_service.DEFAULT_YEARS,
        ge=trends_service.MIN_YEARS,
        le=trends_service.MAX_YEARS,
        description="看最近几年（默认 5）",
    ),
    top_terms: int = Query(
        default=trends_service.DEFAULT_TOP_TERMS,
        ge=1,
        le=trends_service.MAX_TOP_TERMS,
        description="热词最多返回多少个（默认 15）",
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TrendRadar:
    """近 N 年 × 6 个方向的文献数 + 标题热词迁移。

    **纯查询、不做预测**；年份为空 / 早于窗口的文献单列（`no_year` / `older`），
    不混入任何一年。口径写在返回的 `note` 里。
    """
    return TrendRadar.model_validate(
        trends_service.build_trends(
            db, user=current_user, years=years, top_terms=top_terms
        )
    )


@router.get("/documents/stats", summary="文献库存量统计（总数 / 有全文 / 星标 / 我导入的）")
def document_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """文献库页头那根「存量比例条」的数据来源。

    ## 为什么单独一个端点，不塞进列表接口

    列表接口的 `total` 只回答「总共有几篇」，而比例条要的是
    「几篇能直接读全文」。这个数只能聚合出来 —— 靠前端翻页去数是
    O(全部文献) 次请求，198 篇就是 10 次往返。

    ## 四个数的口径

    - `total`：当前用户可见范围内的全部文献
    - `with_file`：有可读原文的（`file_key` 非空），这批能直接进阅读器
    - `starred`：星标的
    - `mine`：**我自己导入的**，不受可见范围影响

    ## `mine` 为什么必须和 `total` 分开（2026-11-17 加）

    新账号的「起步线」要判断的是「这个人自己开始了吗」。用 `total` 判断会出错：
    团队可见（team）+ 公开（public）的文献会把新号直接撑到 85 篇，
    于是一个什么都没做的新人看着像老手，起步提示永远不出现。

    ## 路由顺序很重要

    必须声明在 `/documents/{document_id}` **之前**。否则 FastAPI 会先把
    `stats` 当成一个 document_id 去匹配，返回 422 而不是走这里。
    """
    cond = library.visible_condition(current_user)

    def count(*extra: object) -> int:
        stmt = select(func.count()).select_from(Document).where(cond, *extra)
        return int(db.scalar(stmt) or 0)

    mine = int(
        db.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.owner_id == current_user.id)
        )
        or 0
    )

    return {
        "total": count(),
        # 判据与 `has_file` 筛选、`Document.has_file` 一致（见模型里那段注释）
        "with_file": count(Document.file_key.is_not(None)),
        "starred": count(Document.is_starred.is_(True)),
        "mine": mine,
    }


@router.get("/documents/trend", summary="文献入库趋势（最近 N 个自然月，按月计数）")
def document_trend(
    months: Annotated[int, Query(ge=1, le=24, description="看最近几个月，默认 6")] = 6,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, list[dict[str, object]]]:
    """首页「文献入库趋势」那 6 个数字的数据源。

    ## 为什么要一个专门的端点（2026-11-17）

    以前前端是**分页拉全量文献**再在本地按月数数：`page_size=100`、最多 5 页。
    198 篇时是 2 次请求 / 226 KB，看起来没事；但这是 **O(文献总数)** 的，
    涨到 600 篇就是 5 次请求 / 565 KB，只为了画 6 个点。
    而这个聚合在数据库里是一条 `GROUP BY`。

    ## 为什么在 Python 里分组，不用 SQL 的 strftime / to_char

    `strftime('%Y-%m', …)` 是 SQLite 方言，`to_char` 是 Postgres 方言。
    项目现在跑 SQLite，但为了一个"数月份"的活把方言写进端点不值得：
    只取 `created_at` 一列回去分组，6 个月的量级撑不住内存压力。

    ## 返回的月份是**补齐**的

    没有入库记录的月份返回 `count: 0`，前端不用再补零。
    顺序固定为从早到晚，前端直接喂给图表。

    ## 路由顺序

    必须声明在 `/documents/{document_id}` 之前，否则 `trend` 会被当成 document_id。
    """
    cond = library.visible_condition(current_user)

    # 从本月往回数 months 个自然月
    now = datetime.now()
    year, month = now.year, now.month
    keys: list[str] = []
    for _ in range(months):
        keys.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            year -= 1
            month = 12
    keys.reverse()

    first_year, first_month = (int(part) for part in keys[0].split("-"))
    start = datetime(first_year, first_month, 1)

    counts: dict[str, int] = dict.fromkeys(keys, 0)
    rows = db.execute(
        select(Document.created_at).where(cond, Document.created_at >= start)
    ).all()
    for (created_at,) in rows:
        if isinstance(created_at, datetime):
            key = created_at.strftime("%Y-%m")
        elif created_at is None:
            continue
        else:
            # SQLite 在某些路径下会把 DateTime 存成字符串
            key = str(created_at)[:7]
        if key in counts:
            counts[key] += 1

    return {"months": [{"month": key, "count": counts[key]} for key in keys]}


@router.get("/documents/{document_id}", response_model=DocumentPublic, summary="文献详情")
def get_document(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentPublic:
    """读取单篇文献（严格按可见范围）。"""
    document = library.get_visible(db, current_user, document_id)
    return DocumentPublic.model_validate(document)


@router.patch("/documents/{document_id}", response_model=DocumentPublic, summary="编辑文献")
def update_document(
    document_id: uuid.UUID,
    payload: DocumentUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentPublic:
    """修改元数据、标签、可见范围或星标（仅上传者本人或管理员）。"""
    document = library.get_modifiable(db, current_user, document_id)
    changes = payload.model_dump(exclude_unset=True)

    for field, value in changes.items():
        if field == "tags":
            document.tags = value
            document.tags_text = tags_to_text(value)
        elif field == "visibility":
            document.visibility = value.value if hasattr(value, "value") else value
        elif field == "doi":
            document.doi = normalize_doi(value)
        elif field == "authors":
            document.authors = value or []
            # 可检索文本必须与 JSON 列同一处更新（B3-8）。漏了这一行的话，
            # 「按作者搜」对新改的作者永远搜不到 —— 而列表里明明写着他的名字。
            document.authors_text = list_to_search_text(value)
        elif field == "keywords":
            document.keywords = value or []
            document.keywords_text = list_to_search_text(value)
        else:
            setattr(document, field, value)

    # 标题/年份/DOI 变化会影响去重键与标题键，必须同步重算
    if {"title", "year", "doi"} & set(changes):
        document.dedup_key = build_dedup_key(
            doi=document.doi, title=document.title, year=document.year
        )
        document.title_key = title_key(document.title)

    # 人工改过关键元数据即视为已复核：清掉列表里的「待人工复核」标记。
    # 只改标签/星标/可见范围不算复核，置信度保持原样。
    if REVIEWED_FIELDS & set(changes):
        document.metadata_confidence = 1.0

    db.commit()
    db.refresh(document)

    record_audit(
        db,
        action=AuditAction.document_update,
        actor=current_user,
        target_type="document",
        target_id=document.id,
        detail={"fields": sorted(changes.keys())},
        request=request,
    )
    return DocumentPublic.model_validate(document)


@router.get(
    "/documents/{document_id}/file",
    summary="读取原文文件（供阅读器内嵌显示）",
    response_class=FileResponse,
)
def get_document_file(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """按可见范围读取原文文件流。

    - 用 `inline` 而非 `attachment`：阅读器要在页面内嵌显示，不是触发下载；
    - 文件名走 RFC 5987（`filename*=UTF-8''...`），否则中文文件名在部分浏览器下乱码；
    - **`file_key` 为空是常态不是异常**——多数文献是 DOI/链接导入的，只有题录和摘要。
      这种情况返回 `FILE_NOT_AVAILABLE`，前端据此显示「上传原文」引导而不是报错弹窗。
    """
    document = library.get_visible(db, current_user, document_id)

    if not document.file_key:
        raise ApiError(
            404,
            "FILE_NOT_AVAILABLE",
            "该文献尚无原文文件，请先上传 PDF",
        )

    try:
        path = storage.resolve(document.file_key)
    except storage.StorageError as exc:
        raise ApiError(404, "FILE_NOT_AVAILABLE", "原文文件不可用") from exc

    if not path.is_file():
        # 记录里有 file_key 但磁盘上没有：属于数据不一致，不能静默当「未上传」处理，
        # 否则用户会反复重试上传却查不出原因。
        logger.warning(
            "文献 %s 的原文文件缺失：key=%s", document.id, document.file_key
        )
        raise ApiError(
            404,
            "FILE_MISSING",
            "原文文件已丢失，请重新上传",
        )

    filename = document.file_name or path.name
    # 中文文件名必须做 RFC 5987 编码；同时给一个 ASCII 兜底，兼容老客户端。
    quoted = quote(filename, safe="")
    disposition = f"inline; filename*=UTF-8''{quoted}"
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"

    record_audit(
        db,
        action=AuditAction.document_update,
        actor=current_user,
        target_type="document",
        target_id=document.id,
        detail={"view_file": True},
    )
    db.commit()

    return FileResponse(
        path,
        media_type=media_type,
        headers={"Content-Disposition": disposition},
    )


@router.get(
    "/duplicates/scan",
    response_model=DuplicateScanResponse,
    summary="全库疑似重复扫描（B3）",
)
def scan_duplicates(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    threshold: float = Query(
        default=TITLE_OVERLAP_THRESHOLD,
        ge=0.8,
        le=1.0,
        description=(
            "标题包含度阈值。默认 0.95 是按演示库实测标定的（真阳性 ≥0.985、"
            "假阳性 ≤0.891，见 services/dedup_scan.py）；调到 0.8 会把"
            "『同主题不同论文』也报出来"
        ),
    ),
) -> DuplicateScanResponse:
    """扫一遍自己的库，列出疑似重复的分组。

    ## 为什么是 GET 而不是 POST

    它不改任何数据 —— 只是读一遍、算一遍、返回分组。用 POST 会让前端
    缓存层、重试策略、审计日志都按"写操作"对待一次纯查询。

    ## 为什么只扫「自己能合并的」范围

    合并会删除来源条目。扫进不能合并的条目，用户会看到一堆
    「发现重复但合并不了」的组 —— 那不是功能，是噪音。
    见 `services/dedup_scan.py` 的模块注释。

    ## 为什么相似度阈值可以由调用方调

    0.95 不是拍的，是在演示库 197 篇上量的：真阳性最低 0.985、假阳性最高 0.891
    （见 `services/dedup_scan.py` 模块注释与 `metadata/dedup.py` 的 `title_overlap`）。
    不同学科的标题写法差异很大，所以留了这个旋钮，但**下限锁在 0.8** ——
    再往下就是"同主题就算重复"，那不是查重，是把库搅乱。
    """
    result = dedup_scan.scan(db, viewer=current_user, threshold=threshold)
    return DuplicateScanResponse(
        groups=[
            DuplicateGroup(
                key=group.key,
                keep_id=group.keep_id,
                documents=[
                    DuplicateCandidate(
                        id=doc.id,
                        title=doc.title,
                        year=doc.year,
                        venue=doc.venue,
                        doi=doc.doi,
                        has_file=doc.has_file,
                        file_size=doc.file_size,
                        created_at=doc.created_at,
                        owner_display_name=doc.owner_name,
                        recommended=doc.id == group.keep_id,
                    )
                    for doc in group.documents
                ],
                evidence=[
                    DuplicateEvidence(code=item.code, detail=item.detail, score=item.score)
                    for item in group.evidence
                ],
            )
            for group in result.groups
        ],
        scanned=result.scanned,
        truncated=result.truncated,
        threshold=result.threshold,
    )


@router.post(
    "/export/dossier",
    summary="导出阅读材料包（文献 + 摘录 + 领域标注，C3）",
    response_class=Response,
)
def export_dossier(
    payload: DossierExportRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """把选中的文献连同我的摘录、领域标注导出成一份 Markdown / Word。

    ## 为什么是 POST

    一次要传 200 个 id，放 query string 会超长（浏览器/代理的上限在 2KB~8KB）。
    虽然它语义上是"读"，但请求形体决定必须用 body。

    ## 为什么用 POST 但**不写审计的 success 假记录**

    与 `papers.py` 的 `export_word` 同一口径：先真正生成内容，再记审计。
    反过来写（先记后生成）会在生成抛错时留下"导出成功"的记录。

    ## 为什么错误文案不点名哪篇文献

    `collect` 用的是 `library.get_visible`（不可见按不存在处理）。
    报错时只说"有文献不存在或无权访问"，不说是哪一篇 ——
    点名等于告诉调用者"这个 id 存在但你没权限"，那就成了枚举他人文献的接口。
    """
    content, filename, media_type = dossier_export.build(
        db,
        viewer=current_user,
        document_ids=payload.document_ids,
        fmt=payload.format,
        title=payload.title,
        options=dossier_export.DossierOptions(
            include_abstracts=payload.include_abstracts,
            include_notes=payload.include_notes,
            include_defects=payload.include_defects,
        ),
    )

    record_audit(
        db,
        action=AuditAction.document_export,
        result=AuditResult.success,
        actor=current_user,
        target_type="document_set",
        detail={
            "count": len(payload.document_ids),
            "format": payload.format,
            "bytes": len(content),
            "include_abstracts": payload.include_abstracts,
        },
        request=request,
    )

    # 文件名含中文，RFC 5987 编码 + ASCII 兜底，避免下载成乱码
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return Response(content=content, media_type=media_type, headers={"Content-Disposition": disposition})


@router.post(
    "/documents/{document_id}/merge",
    response_model=MergeResult,
    summary="合并重复文献（手动合并）",
)
def merge_documents(
    document_id: uuid.UUID,
    payload: MergeRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MergeResult:
    """把 source_ids 中的文献合并进目标文献，并删除被合并条目。

    仅允许合并自己上传的文献（管理员可代为处理），避免误删他人数据。
    """
    target = library.get_modifiable(db, current_user, document_id)

    sources: list[Document] = []
    for source_id in payload.source_ids:
        if source_id == document_id:
            continue
        source = library.get_visible(db, current_user, source_id)
        if not library.can_modify(current_user, source):
            record_audit(
                db,
                action=AuditAction.permission_denied,
                result=AuditResult.denied,
                actor=current_user,
                target_type="document",
                target_id=source_id,
                reason="尝试合并他人上传的文献",
                request=request,
            )
            raise ApiError(403, "PERMISSION_DENIED", "只能合并自己上传的文献")
        sources.append(source)

    if not sources:
        raise ApiError(422, "NO_SOURCE_TO_MERGE", "没有可合并的来源文献")

    merged_ids = [item.id for item in sources]
    merged_titles = [item.title for item in sources]
    library.merge_documents(db, target, sources)

    record_audit(
        db,
        action=AuditAction.document_merge,
        actor=current_user,
        target_type="document",
        target_id=target.id,
        detail={"merged_ids": [str(item) for item in merged_ids], "merged_titles": merged_titles},
        request=request,
    )
    return MergeResult(
        target=DocumentPublic.model_validate(target),
        merged_ids=merged_ids,
        message=f"已合并 {len(merged_ids)} 篇文献到《{target.title}》",
    )


@router.delete(
    "/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除文献",
)
def delete_document(
    document_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """删除文献及其原文文件（仅上传者本人或管理员）。"""
    document = library.get_modifiable(db, current_user, document_id)
    title = document.title
    library.delete_document(db, document)

    record_audit(
        db,
        action=AuditAction.document_delete,
        actor=current_user,
        target_type="document",
        target_id=document_id,
        detail={"title": title},
        request=request,
    )


@router.post(
    "/citation-expand",
    response_model=CitationExpandResult,
    summary="按引文关系扩展候选文献（A-2，只产出候选不入库）",
)
def citation_expand(
    payload: CitationExpandRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CitationExpandResult:
    """从选中文献出发，取它们的参考文献或被引文献作为候选。

    刻意不写库：引文网络的候选里混着大量不相关条目，让用户勾选比事后清理更省事。
    返回里带 `failed` 明细，某个源不支持、被限流、种子缺 DOI 都会如实列出，
    避免用户把"没结果"误读成"这篇文献确实没有引文"。
    """
    seeds: list[Document] = []
    for document_id in payload.document_ids:
        # 越权读统一按 404 处理（与文献详情的口径一致，防探测）
        seeds.append(library.get_visible(db, current_user, document_id))

    result = citation_graph.expand_citations(
        db,
        actor=current_user,
        seeds=seeds,
        direction=payload.direction,
        depth=payload.depth,
        per_seed=payload.per_seed,
    )

    record_audit(
        db,
        action=AuditAction.citation_expand,
        actor=current_user,
        target_type="document",
        target_id=str(payload.document_ids[0]),
        detail={
            "direction": payload.direction,
            "depth": payload.depth,
            "seeds": result["seeds"],
            "candidates": len(result["candidates"]),
            "failed": len(result["failed"]),
        },
    )
    return CitationExpandResult.model_validate(result)


@router.post(
    "/citation-expand/import",
    response_model=CitationImportResult,
    summary="把引文扩展的候选入库（B3-12，服务端重取元数据）",
)
def citation_expand_import(
    payload: CitationImportRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CitationImportResult:
    """勾选的候选落库。**请求里只有「去哪个源取哪一条」，没有元数据**。

    ## 为什么不接收前端传的元数据

    改一个 DOI 就能把 A 论文写成 B 论文的 DOI，而 `dedup_key` 会按它算 ——
    之后真导入 B 时被判成「重复」直接跳过。这类脏数据不会报错，
    只会在某天发现「库里那篇的作者怎么是别人」。详见 `sources/refetch.py`。

    ## 单条失败不中断

    50 条候选里有一条在源上被删了、或者限流，不该让另外 49 条也进不来。
    失败的明细随结果返回（`failed`），数量与原因都摆出来 ——
    用户点了 5 条只进 3 条时必须知道另外 2 条为什么没进。

    ## 顺序与去重

    按请求顺序逐条抓、逐条落库：同一条候选重复出现时，第一次建库、
    第二次会被 `find_owned_duplicate` 判成重复并计入 `duplicates`。
    这样「用户重复勾了两次」的结果是可预期的（进 1 条 + 1 条重复提示），
    而不是「进了 2 条一模一样的」。
    """
    created: list[Document] = []
    duplicates: list[DuplicateInfo] = []
    possible: list[DuplicateInfo] = []
    possible_ids: set[uuid.UUID] = set()
    failed: list[CitationImportFailure] = []

    for candidate in payload.candidates:
        try:
            metadata, channel = refetch.fetch_by_id(candidate.source, candidate.external_id)
        except refetch.RefetchError as exc:
            failed.append(
                CitationImportFailure(
                    source=candidate.source,
                    external_id=candidate.external_id,
                    reason=str(exc),
                    kind=exc.kind,
                )
            )
            continue

        # 落到与上传/导入同一条管线（`_persist_candidates`）：
        # 判重、疑似重复、标签、归属校验都在那里，另写一份必然分叉
        result = _persist_candidates(
            db,
            requester=current_user,
            candidates=[(metadata, DocumentSource.citation.value)],
            visibility=payload.visibility,
            tags=[],
            request=request,
        )
        created.extend(result.created)
        duplicates.extend(result.duplicates)
        for item in result.possible_duplicates:
            if item.id not in possible_ids:
                possible_ids.add(item.id)
                possible.append(item)
        # 渠道（crossref / semantic_scholar）写进 `source`，与 `source_type` 分开记
        for document in result.created:
            document.source = channel
        db.commit()

    created_count = len(created)
    duplicate_count = len(duplicates)
    failed_count = len(failed)
    if created_count == 0 and failed_count == 0:
        message = f"这 {duplicate_count} 条都已在你库里，没有新增"
    elif failed_count == 0:
        message = f"已导入 {created_count} 篇" + (
            f"，{duplicate_count} 条重复已跳过" if duplicate_count else ""
        )
    else:
        message = (
            f"已导入 {created_count} 篇，{failed_count} 条取不到元数据"
            + (f"，{duplicate_count} 条重复已跳过" if duplicate_count else "")
        )

    record_audit(
        db,
        action=AuditAction.citation_expand_import,
        actor=current_user,
        target_type="document",
        detail={
            "requested": len(payload.candidates),
            "created": created_count,
            "duplicates": duplicate_count,
            "failed": failed_count,
        },
        request=request,
    )

    return CitationImportResult(
        created=[DocumentPublic.model_validate(row) for row in created],
        duplicates=duplicates,
        possible_duplicates=possible,
        failed=failed,
        message=message,
    )


@router.get(
    "/topics",
    response_model=TopicClusterResult,
    summary="按标签共现做主题聚类（A-3）",
)
def topic_clusters(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TopicClusterResult:
    """对可见文献的标签做共现聚类，返回主题簇与覆盖文献数。

    只统计有标签的文献；聚类结果不含语义相似能力（那是向量检索的范畴，见 R28），
    这一点写在 note 里随结果一起返回，避免被误读成语义聚类。
    """
    result = topic_cluster.cluster_topics(db, user=current_user)
    return TopicClusterResult.model_validate(result)


# ---------------- B-4 文献笔记 ----------------


@router.get(
    "/notes",
    response_model=list[NoteWithDoc],
    summary="我的全部笔记（跨文献，按时间倒序）",
)
def list_my_notes(
    limit: int = Query(200, ge=1, le=500, description="最多几条（默认 200）"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[NoteWithDoc]:
    """痕迹条在没有指定文献的页面上用它（B4-18）。

    ## 为什么带文献标题

    跨文献列表里每条都要显示「这条笔记属于哪篇」。前端拿 `document_id`
    自己反查要么再发 N 个请求、要么显示一串 UUID —— 都在标题里能用
    一次 join 解决的事，不该推给前端。

    ## 为什么不做分页

    见 `notes.MY_NOTES_LIMIT`。痕迹条要的是「一共积累了多少」，
    分页会让那个数字变成「第一页的条数」。
    """
    rows, _truncated = notes.list_my_notes(db, user=current_user, limit=limit)
    if not rows:
        return []
    # 一次查出这些笔记涉及的文献标题（最多 200 个 id，单条 IN 查询）
    document_ids = {row.document_id for row in rows}
    titles = dict(
        db.execute(
            select(Document.id, Document.title).where(Document.id.in_(document_ids))
        ).all()
    )
    out: list[NoteWithDoc] = []
    for row in rows:
        item = NoteWithDoc.model_validate(row)
        item.document_title = titles.get(row.document_id) or ""
        out.append(item)
    return out


@router.get(
    "/documents/{document_id}/notes",
    response_model=list[NotePublic],
    summary="某篇文献下的我的笔记",
)
def list_document_notes(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[NotePublic]:
    rows = notes.list_notes(db, user=current_user, document_id=document_id)
    return [NotePublic.model_validate(row) for row in rows]


@router.post(
    "/documents/{document_id}/notes",
    response_model=NotePublic,
    status_code=status.HTTP_201_CREATED,
    summary="新建文献笔记",
)
def create_document_note(
    document_id: uuid.UUID,
    payload: NoteCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotePublic:
    note = notes.create_note(
        db,
        user=current_user,
        document_id=document_id,
        content=payload.content,
        title=payload.title,
        citations=payload.citations,
        # 阅读摘录的定位锚点：段落号（逐段对照）/ 页码（PDF 原文，B3-18）；
        # 两个都不给 = 问答沉淀
        paragraph_index=payload.paragraph_index,
        page=payload.page,
        anchor_before=payload.anchor_before,
        anchor_after=payload.anchor_after,
        comment=payload.comment,
    )
    record_audit(
        db,
        action=AuditAction.note_create,
        actor=current_user,
        target_type="document_note",
        target_id=note.id,
        detail={
            "document_id": str(document_id),
            "chars": len(note.content),
            # 摘录与问答沉淀在审计里要能分开统计：前者是阅读行为，后者是沉淀行为。
            # 判据用 `is_excerpt()` 而不是只看段落号 —— PDF 摘录只有页码（B3-18），
            # 只看段落号会把它记成「问答沉淀」，统计里凭空多出一批笔记、少一批摘录
            "kind": "excerpt" if payload.is_excerpt() else "note",
        },
        request=request,
    )
    return NotePublic.model_validate(note)


@router.get(
    "/notes/{note_id}",
    response_model=NoteWithDoc,
    summary="单条笔记详情（F1）",
)
def get_my_note(
    note_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NoteWithDoc:
    """按 id 取一条笔记，带文献标题。

    ## 为什么要单独一个接口

    详情页 `/notes/:id` 直接打开（刷新、分享链接、从浏览器历史进来）时必须
    能按 id 取。否则前端只能拉 200 条 `GET /notes` 再 `find` ——
    超过 `MY_NOTES_LIMIT` 时**静默找不到**，表现为「链接点开是空白」。

    `document_title` 必须带：详情页标题下方要显示「来自哪篇文献」，
    只给 UUID 的话用户无法判断这条笔记在说什么。
    """
    note = notes.get_note(db, user=current_user, note_id=note_id)
    data = NoteWithDoc.model_validate(note)
    data.document_title = (
        db.scalar(select(Document.title).where(Document.id == note.document_id)) or ""
    )
    return data


@router.patch(
    "/notes/{note_id}",
    response_model=NotePublic,
    summary="修改文献笔记的批注与标题",
)
def update_document_note(
    note_id: uuid.UUID,
    payload: NoteUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotePublic:
    """只开放批注与标题。

    正文与段落号不给改：正文一改锚点就对不上，这条摘录会安静地指向另一段。
    要改正文请删掉重摘 —— 这不是限制，是防止出现"看起来对、实际指错"的数据。
    """
    note = notes.update_note(
        db,
        user=current_user,
        note_id=note_id,
        comment=payload.comment,
        title=payload.title,
    )
    record_audit(
        db,
        action=AuditAction.note_create,
        actor=current_user,
        target_type="document_note",
        target_id=note.id,
        detail={"updated": True, "commented": payload.comment is not None},
        request=request,
    )
    return NotePublic.model_validate(note)


@router.post(
    "/notes/from-message",
    response_model=NotePublic,
    status_code=status.HTTP_201_CREATED,
    summary="把问答回答沉淀为文献笔记（含引用快照）",
)
def create_note_from_message(
    payload: NoteFromMessage,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotePublic:
    note = notes.create_from_message(
        db,
        user=current_user,
        message_id=payload.message_id,
        document_id=payload.document_id,
        title=payload.title,
    )
    record_audit(
        db,
        action=AuditAction.note_create,
        actor=current_user,
        target_type="document_note",
        target_id=note.id,
        detail={
            "document_id": str(payload.document_id),
            "from_message": str(payload.message_id),
            "citations": len(note.citations),
        },
        request=request,
    )
    return NotePublic.model_validate(note)


@router.delete(
    "/notes/{note_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除文献笔记",
)
def delete_document_note(
    note_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    notes.delete_note(db, user=current_user, note_id=note_id)
    record_audit(
        db,
        action=AuditAction.note_delete,
        actor=current_user,
        target_type="document_note",
        target_id=note_id,
        request=request,
    )


# ---------------- C-1 参考文献格式导出 ----------------

_STYLE_FILENAME = {
    "gbt7714": ("references-gbt7714.txt", "text/plain; charset=utf-8"),
    "apa": ("references-apa.txt", "text/plain; charset=utf-8"),
    "ieee": ("references-ieee.txt", "text/plain; charset=utf-8"),
    "bibtex": ("references.bib", "application/x-bibtex; charset=utf-8"),
}


@router.post(
    "/citations/export",
    summary="导出参考文献（GB/T 7714 / APA / IEEE / BibTeX）",
)
def export_citations(
    payload: CitationExportRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """把选中文献导出为指定格式的参考文献文本。

    只导出当前用户可见的文献；任一不可见即整体拒绝（404），避免"部分导出"掩盖越权。
    """
    if not payload.document_ids:
        raise ApiError(422, "EMPTY_SELECTION", "请至少选择一篇文献")

    documents: list[Document] = []
    for document_id in payload.document_ids:
        documents.append(library.get_visible(db, current_user, document_id))

    text = citation_format.format_references(documents, payload.style)
    if not text.strip():
        raise ApiError(422, "EMPTY_RESULT", "所选文献没有可导出的内容")

    filename, media_type = _STYLE_FILENAME[payload.style]
    record_audit(
        db,
        action=AuditAction.citation_export,
        actor=current_user,
        target_type="document",
        target_id=str(payload.document_ids[0]),
        detail={
            "style": payload.style,
            "count": len(documents),
            "chars": len(text),
        },
        request=request,
    )
    return Response(
        content=text,
        media_type=media_type,
        headers={
            # RFC 5987：中文文件名需要用 filename* 携带 UTF-8 编码
            "Content-Disposition": f"attachment; filename={filename}; filename*=UTF-8''{filename}",
        },
    )


# --------------------------------------------------------------------------
# 研究方向（2026-11-22 文献库分区）
#
# 路由用 /projects 而不是 /documents/projects：后者会被动态路由
# /documents/{document_id} 匹配掉（FastAPI 按注册顺序匹配）。
# --------------------------------------------------------------------------


@router.get("/projects", response_model=ProjectList, summary="研究方向列表（含各方向文献数）")
def list_projects(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectList:
    """列出当前用户的研究方向，附带每个方向的文献数与未分类数。

    未分类数一并返回，前端切换条就不用再发一次请求。
    """
    projects, counts, uncategorized = project_service.list_projects(db, current_user)
    items = [
        ProjectPublic(
            id=p.id,
            name=p.name,
            subject=p.subject,
            description=p.description,
            color=p.color,
            is_archived=p.is_archived,
            created_at=p.created_at,
            updated_at=p.updated_at,
            document_count=count,
            can_edit=project_service.can_edit(current_user, p),
        )
        for p, count in zip(projects, counts, strict=True)
    ]
    return ProjectList(items=items, uncategorized=uncategorized)


@router.post(
    "/projects",
    response_model=ProjectPublic,
    status_code=status.HTTP_201_CREATED,
    summary="新建研究方向",
)
def create_project(
    payload: ProjectCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectPublic:
    project = project_service.create_project(db, current_user, payload)
    return ProjectPublic(
        id=project.id,
        name=project.name,
        subject=project.subject,
        description=project.description,
        color=project.color,
        is_archived=project.is_archived,
        created_at=project.created_at,
        updated_at=project.updated_at,
        document_count=0,
        can_edit=True,
    )


@router.patch("/projects/{project_id}", response_model=ProjectPublic, summary="修改研究方向")
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectPublic:
    project = project_service.update_project(db, current_user, project_id, payload)
    projects, counts, _ = project_service.list_projects(db, current_user)
    count = next((c for p, c in zip(projects, counts, strict=True) if p.id == project.id), 0)
    return ProjectPublic(
        id=project.id,
        name=project.name,
        subject=project.subject,
        description=project.description,
        color=project.color,
        is_archived=project.is_archived,
        created_at=project.created_at,
        updated_at=project.updated_at,
        document_count=count,
        can_edit=True,
    )


@router.delete("/projects/{project_id}", summary="删除研究方向（产出退回未分类）")
def delete_project(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int | dict[str, int]]:
    """删除方向。文献与**全部产出**（综述/论文/实验/成果/投稿）退回未分类。

    返回两个字段：
    - `documents_uncategorized`：文献退回条数。**保留原名**——前端 `api/library.ts`
      一直读它，改字段名会让「删除方向」的提示变成 0 篇（静默失效）。
    - `uncategorized`：按表分列的明细，供前端提示「3 篇文献、1 篇综述已退回未分类」。
    """
    moved = project_service.delete_project(db, current_user, project_id)
    return {
        "documents_uncategorized": moved.get("documents", 0),
        "uncategorized": moved,
    }


@router.post(
    "/documents/batch-project",
    response_model=BatchProjectResult,
    summary="批量设置文献归属方向",
)
def batch_set_project(
    payload: BatchProjectRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BatchProjectResult:
    """一次把多篇文献归到某个方向（`project_id=null` 表示移到未分类）。

    用 POST 而不是 PATCH：`PATCH /documents/{document_id}` 是动态路由，
    注册在前会把这个路径当成 document_id 吃掉。
    """
    updated, skipped, previous = project_service.batch_assign(
        db, current_user, payload.document_ids, payload.project_id
    )
    return BatchProjectResult(
        updated=updated,
        skipped=skipped,
        previous=[
            BatchProjectAssignment(document_id=doc_id, project_id=pid)
            for doc_id, pid in previous
        ],
    )
