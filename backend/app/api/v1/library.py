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
from sqlalchemy import func, or_, select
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
from app.db.session import get_db
from app.models.audit import AuditAction, AuditResult
from app.models.document import Document, DocumentSource, DocumentVisibility
from app.models.user import User
from app.schemas.citation import (
    CitationExpandRequest,
    CitationExpandResult,
    CitationExportRequest,
)
from app.schemas.document import (
    MAX_YEAR,
    MIN_YEAR,
    DocumentFulltextResult,
    DocumentImportRequest,
    DocumentPage,
    DocumentPublic,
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
)
from app.schemas.note import NoteCreate, NoteFromMessage, NotePublic, NoteUpdate
from app.schemas.topic import TopicClusterResult
from app.services import (
    citation_format,
    dedup_scan,
    dossier_export,
    citation_graph,
    library,
    notes,
    rag,
    storage,
    topic_cluster,
)
from app.services.audit import record_audit
from app.services.metadata import (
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
from app.services.metadata.dedup import TITLE_OVERLAP_THRESHOLD, tag_search_pattern, tags_to_text

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/library", tags=["文献库"])

MAX_PDF_BYTES = 50 * 1024 * 1024
MAX_TEXT_BYTES = 5 * 1024 * 1024

PDF_SUFFIXES = {".pdf"}
TEXT_SUFFIXES = {".bib", ".bibtex", ".txt"}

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
                **file_fields,
            )
        )

    for document in created:
        db.add(document)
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

    # 导入即归属（2026-11-22）：校验归属后把这批新文献直接写入方向
    if created and project_id is not None:
        project_service._get_owned(db, requester, project_id)  # 越权/不存在 → 404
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
            415, "UNSUPPORTED_FILE_TYPE", "仅支持 PDF 或 BibTeX（.bib/.bibtex/.txt）文件"
        )

    tag_list = [item for item in tags.split(",") if item.strip()]

    if suffix in TEXT_SUFFIXES:
        raw = file.file.read(MAX_TEXT_BYTES + 1)
        if len(raw) > MAX_TEXT_BYTES:
            raise ApiError(413, "FILE_TOO_LARGE", "文本文件超过 5 MB 限制")
        text = raw.decode("utf-8", errors="replace")
        parsed = parse_bibtex(text)
        if not parsed:
            raise ApiError(
                422,
                "METADATA_INSUFFICIENT",
                "未能从该 BibTeX 文件中解析出任何条目，请检查格式或改用手工录入",
            )
        return _persist_candidates(
            db,
            requester=current_user,
            candidates=[(item, DocumentSource.bibtex.value) for item in parsed],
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
        # 判定为重复，清理刚写入的孤儿文件
        storage.delete(stored.key)
    return result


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


@router.get("/documents", response_model=DocumentPage, summary="文献列表（按可见范围过滤）")
def list_documents(
    q: str | None = Query(default=None, max_length=200, description="标题/摘要/期刊/DOI 关键词"),
    tag: str | None = Query(default=None, max_length=64, description="按标签精确过滤"),
    starred: bool | None = Query(default=None, description="仅看星标"),
    year: int | None = Query(default=None, ge=MIN_YEAR, le=MAX_YEAR),
    visibility: DocumentVisibility | None = Query(default=None, description="按可见范围过滤"),
    project_id: str | None = Query(
        default=None,
        description="按研究方向过滤：UUID，或传 none 只看未分类；不传则不过滤",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentPage:
    """分页列出当前用户可见的文献。"""
    conditions = [library.visible_condition(current_user)]

    if q:
        pattern = f"%{q.strip()}%"
        conditions.append(
            or_(
                Document.title.ilike(pattern),
                Document.abstract.ilike(pattern),
                Document.venue.ilike(pattern),
                Document.doi.ilike(pattern),
            )
        )
    if tag:
        conditions.append(Document.tags_text.like(tag_search_pattern(tag)))
    if starred is not None:
        conditions.append(Document.is_starred.is_(starred))
    if year is not None:
        conditions.append(Document.year == year)
    if visibility is not None:
        conditions.append(Document.visibility == visibility.value)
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

    total = db.scalar(select(func.count()).select_from(Document).where(*conditions)) or 0
    rows = db.scalars(
        select(Document)
        .where(*conditions)
        .order_by(Document.is_starred.desc(), Document.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return DocumentPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[DocumentPublic.model_validate(row) for row in rows],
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
    - `with_file`：有 PDF 的（`file_name` 非空），这批能直接进阅读器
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
        "with_file": count(Document.file_name.is_not(None)),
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
        # 阅读摘录的锚点；全空表示这是问答沉淀的笔记
        paragraph_index=payload.paragraph_index,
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
            # 摘录与问答沉淀在审计里要能分开统计：前者是阅读行为，后者是沉淀行为
            "kind": "excerpt" if note.paragraph_index is not None else "note",
        },
        request=request,
    )
    return NotePublic.model_validate(note)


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


@router.delete("/projects/{project_id}", summary="删除研究方向（文献退回未分类）")
def delete_project(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    moved = project_service.delete_project(db, current_user, project_id)
    return {"documents_uncategorized": moved}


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
