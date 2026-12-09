"""AI 文献综述接口（FR2.5）。

可见性与权限：
- 综述可见范围：本人 + 管理员；
- 生成/删除：本人或管理员；
- 生成需要配置大模型（未配置时返回 `422 MODEL_NOT_CONFIGURED`，**不会用规则拼凑内容冒充模型输出**）。
"""

import logging
import uuid
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, or_, select, true
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction, AuditResult
from app.models.job import JobKind, JobStatus
from app.models.review import Review
from app.models.user import User, UserRole
from app.schemas.job import JobAccepted
from app.schemas.review import (
    CitationCheckPublic,
    ExcerptAppend,
    ExcerptTarget,
    ExtractionCellResult,
    ExtractionCellUpdate,
    ExtractionEditPage,
    ExtractionEditPublic,
    GenerateReviewRequest,
    ReviewCitation,
    ReviewDetail,
    ReviewPage,
    ReviewPublic,
    ReviewDocumentUpdate,
    ReviewSection,
    ReviewVersionPage,
    ReviewVersionPublic,
    SectionSource,
    SectionUpdateRequest,
    SectionUpdateResult,
)
from app.services import job_runner
from app.services import project_scope
from app.services import jobs as jobs_service
from app.services import review as review_service
from app.services import review_document
from app.services import review_edit
from app.services import review_export
from app.services.audit import record_audit
from app.services.llm_providers import default_model_name

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/reviews", tags=["文献综述（FR2.5）"])

#: job.error_code → HTTP 状态码。同步模式要把 job 的失败翻回业务异常，
#: 状态码必须与改造前一致，否则前端的分支判断（422 提示去配模型、
#: 502 提示重试）会全部走错。
_ERROR_STATUS: dict[str, int] = {
    "MODEL_NOT_CONFIGURED": 422,
    "NO_DOCUMENTS": 422,
    "NO_CHUNKS": 422,
    "LLM_CALL_FAILED": 502,
    "OWNER_NOT_FOUND": 404,
    "KIND_NOT_SUPPORTED": 500,
}


def _error_status(code: str | None) -> int:
    """错误码翻状态码。未知码一律 500 —— 宁可报「服务器错误」也不要伪装成 4xx。"""
    return _ERROR_STATUS.get(code or "", 500)


def _visible_condition(user: User):
    """综述可见范围：管理员全部，其余仅本人。"""
    if user.role == UserRole.admin.value:
        return true()
    return or_(Review.owner_id == user.id)


def _owner_display(db: Session, owner_id: uuid.UUID) -> str | None:
    owner = db.get(User, owner_id)
    if owner is None:
        return None
    return owner.full_name or owner.username


def _to_public(db: Session, review: Review) -> ReviewPublic:
    data = ReviewPublic.model_validate(review)
    data.owner_display_name = _owner_display(db, review.owner_id)
    return data


def _section_citations(item: dict) -> list[str]:
    """章节引用键：正文中的 [K编号] 标记 + 显式 citations 字段（去重排序）。"""
    body = str(item.get("content") or "")
    keys = review_service.CITATION_RE.findall(body)
    declared = item.get("citations")
    if isinstance(declared, list):
        keys.extend(str(key) for key in declared if str(key))
    return sorted(set(keys))


def _str_list(value: object) -> list[str]:
    """JSON 里的字符串列表。类型不对就当没有 —— 历史数据不保证结构。"""
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, str)]


def _int_list(value: object) -> list[int]:
    if not isinstance(value, list):
        return []
    return [int(item) for item in value if isinstance(item, int) and not isinstance(item, bool)]


def _section_sources(item: dict) -> list[SectionSource]:
    """一节的依据行。**逐字段校验**：历史数据可能只有 document_id。"""
    raw = item.get("used_documents")
    if not isinstance(raw, list):
        return []
    result: list[SectionSource] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        document_id = str(entry.get("document_id") or "")
        if document_id == "":
            continue
        result.append(
            SectionSource(
                document_id=document_id,
                title=str(entry.get("title") or "未命名文献"),
                row_number=int(entry.get("row_number") or 0),
                via=str(entry.get("via") or "declared"),
            )
        )
    return result


def _to_detail(db: Session, review: Review) -> ReviewDetail:
    data = ReviewDetail.model_validate(review)
    data.owner_display_name = _owner_display(db, review.owner_id)

    content = review.content or {}
    sections = content.get("sections")
    if isinstance(sections, list):
        data.sections = [
            ReviewSection(
                heading=str(item.get("heading") or ""),
                content=str(item.get("content") or ""),
                citations=_section_citations(item),
                # 追溯信息（B4-4）：老综述没有这些键 → 空列表，前端不显示「依据」
                used_documents=_section_sources(item),
                out_of_scope_keys=_str_list(item.get("out_of_scope_keys")),
                row_pool=_int_list(item.get("row_pool")),
                revision=int(item.get("revision") or 1),
            )
            for item in sections
            if isinstance(item, dict)
        ]

    table = content.get("comparison_table")
    data.comparison_table = table if isinstance(table, dict) else None

    extraction = content.get("extraction_table")
    data.extraction_table = extraction if isinstance(extraction, dict) else None
    # 只有详情带这个计数：列表页 10 行就要 10 次 count，不值得
    data.extraction_edits_total = review_edit.count_edits(db, review.id)

    timeline = content.get("timeline")
    data.timeline = [item for item in timeline if isinstance(item, dict)] if isinstance(timeline, list) else []

    gaps = content.get("research_gaps")
    data.research_gaps = [str(item) for item in gaps] if isinstance(gaps, list) else []

    citations = content.get("citations")
    if isinstance(citations, list):
        parsed: list[ReviewCitation] = []
        for item in citations:
            if not isinstance(item, dict):
                continue
            try:
                parsed.append(ReviewCitation.model_validate(item))
            except Exception:  # noqa: BLE001 - 历史数据字段缺失时跳过该条引用
                logger.warning("综述 %s 的引用条目字段不完整，已跳过", review.id)
        data.citations = parsed

    # 给每条引用补上「读者可见序号」（B4-6b）：正文角标要显示 `[3]` 而不是 `[K6]`，
    # 且必须与 Word 导出同一套编号 —— 所以用 `review_export` 那份映射，
    # 不在前端重算（两处各算一遍迟早分叉，而分叉是静默的）。
    numbering = review_export.citation_numbering(content)
    for citation in data.citations:
        number = numbering.get(review_export.normalize_citation_key(citation.key))
        citation.number = int(number) if number else None

    check = content.get("citation_check")
    if isinstance(check, dict):
        data.citation_check = CitationCheckPublic.model_validate(check)

    # 论断级审计（R9，2026-12-03）
    claim_audit = content.get("claim_audit")
    data.claim_audit = claim_audit if isinstance(claim_audit, dict) else None

    retrieval_mode = content.get("retrieval_mode")
    data.retrieval_mode = str(retrieval_mode) if retrieval_mode else None
    mode = content.get("generation_mode")
    data.generation_mode = str(mode) if mode else None
    # 整篇版本号（B4-7）：前端进入编辑时记住它，保存时回传做乐观锁
    data.doc_revision = review_document.document_revision(content)
    return data


def _get_review(
    db: Session,
    user: User,
    review_id: uuid.UUID,
    *,
    for_modify: bool = False,
    request: Request | None = None,
) -> Review:
    """按可见范围读取综述；不可见按不存在处理。"""
    review = db.get(Review, review_id)
    if review is None:
        raise ApiError(404, "REVIEW_NOT_FOUND", "综述不存在")

    is_owner = review.owner_id == user.id
    is_admin = user.role == UserRole.admin.value
    if not (is_owner or is_admin):
        raise ApiError(404, "REVIEW_NOT_FOUND", "综述不存在")

    if for_modify and not (is_owner or is_admin):
        if request is not None:
            record_audit(
                db,
                action=AuditAction.permission_denied,
                result=AuditResult.denied,
                actor=user,
                target_type="review",
                target_id=review.id,
                reason="尝试操作他人综述",
                request=request,
            )
        raise ApiError(403, "PERMISSION_DENIED", "只能操作自己的综述")
    return review


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="生成文献综述（含引用校验）",
    response_model=None,
    responses={
        201: {"model": ReviewDetail, "description": "同步模式：直接返回综述详情"},
        202: {"model": JobAccepted, "description": "异步模式：返回任务 id，轮询 GET /jobs/{id}"},
    },
)
def generate_review(
    payload: GenerateReviewRequest,
    request: Request,
    background: BackgroundTasks,
    async_mode: bool = Query(
        default=False,
        alias="async",
        description="true = 立即返回 202 + job_id，后台生成；false = 同步等待结果（旧行为）",
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """基于文献库片段生成综述，并返回引用校验结果（可溯源率与不可溯源章节）。

    ## 两种模式（B2-6，2026-12-04）

    | `?async=` | 返回 | 何时用 |
    |---|---|---|
    | `false`（默认）| `201` + `ReviewDetail` | 脚本 / 测试 / 任何不想轮询的调用方 |
    | `true` | `202` + `JobAccepted` | 前端。关掉页面再回来仍能看到进度与结果 |

    **两种模式跑的是同一段代码**：都先建 job，都走 `job_runner` 里的 handler。
    同步模式只是在同一进程内把它跑完再把结果读出来 —— 这样同步模式也会留下
    job 历史，不会出现「两条链路、其中一条慢慢腐坏」。

    未配置大模型时：同步返回 `422 MODEL_NOT_CONFIGURED`，
    异步则在 job 里记 `error_code=MODEL_NOT_CONFIGURED`（202 已经返回了，
    没法再改 HTTP 状态码）。**都不会用规则拼凑内容冒充模型输出**。
    """
    job = jobs_service.enqueue(
        db,
        owner=current_user,
        kind=JobKind.review.value,
        title=f"生成文献综述：{payload.topic}"[:256],
        payload={
            "topic": payload.topic,
            "doc_ids": [str(item) for item in payload.doc_ids],
            "tag": payload.tag,
            "year": payload.year,
            "max_documents": payload.max_documents,
            "max_chunks": payload.max_chunks,
            # 维度是这次生成的一部分配置，必须进 payload ——
            # 否则后台任务重跑时拿不到用户选的列，表头会悄悄变回默认四项
            "dimensions": payload.dimensions,
        },
        # 分节撰写让步数可变（固定阶段 + 每节一步），交给服务层算 ——
        # 这里写死 len(STAGES) 会让进度条在「写 5 节」那一段停住不动
        progress_total=review_service.progress_total(),
    )

    if async_mode:
        background.add_task(job_runner.run_job, job.id)
        accepted = JobAccepted(
            job_id=job.id,
            kind=job.kind,
            title=job.title,
            message="综述正在后台生成，可以关掉页面，回来再看结果",
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=jsonable_encoder(accepted),
        )

    # 同步：在同一会话里跑完。跑完 job 已有 result_ref / error_code
    job_runner.run_job(job.id, session=db)
    db.refresh(job)
    if job.status == JobStatus.failed.value:
        # 把 job 的错误翻回业务异常，保持改造前的状态码与错误码
        raise ApiError(
            _error_status(job.error_code),
            job.error_code or "GENERATE_FAILED",
            job.error or "综述生成失败",
        )
    if job.status == JobStatus.cancelled.value:
        raise ApiError(409, "JOB_CANCELLED", "任务已取消")
    if not job.result_ref:
        raise ApiError(500, "NO_RESULT", "任务成功但没有结果，属于实现缺陷，请反馈")
    review = db.get(Review, uuid.UUID(job.result_ref))
    if review is None:
        raise ApiError(500, "NO_RESULT", "任务结果已不存在")
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_to_detail(db, review)),
    )


@router.get("", response_model=ReviewPage, summary="综述列表")
def list_reviews(
    status_filter: str | None = Query(default=None, alias="status", max_length=20),
    mine: bool = Query(default=False),
    project_id: uuid.UUID | None = Query(
        default=None, description="只看该课题的综述；不传 = 全部"
    ),
    uncategorized: bool = Query(default=False, description="只看未分类（未归任何课题）"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReviewPage:
    """列出可见综述。可按课题过滤（三态语义见 `services/project_scope`）。"""
    conditions = [_visible_condition(current_user)]
    if status_filter:
        conditions.append(Review.status == status_filter)
    if mine:
        conditions.append(Review.owner_id == current_user.id)

    # 课题过滤：三态（全部 / 某课题 / 未分类）。**total 走同一批 conditions**，
    # 否则会出现「共 9 条但只列出 3 条」—— 分页器按 total 算页数就会多出空页。
    pid, only_unc = project_scope.resolve_project_scope(
        project_id=project_id, uncategorized=uncategorized
    )
    if pid is not None:
        conditions.append(Review.project_id == pid)
    elif only_unc:
        conditions.append(Review.project_id.is_(None))

    total = db.scalar(select(func.count()).select_from(Review).where(*conditions)) or 0
    rows = db.scalars(
        select(Review)
        .where(*conditions)
        .order_by(Review.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return ReviewPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[_to_public(db, row) for row in rows],
    )


@router.get("/{review_id}", response_model=ReviewDetail, summary="综述详情")
def get_review(
    review_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReviewDetail:
    """读取综述详情（含章节、对比表、时间线、研究空白、引用与校验结果）。"""
    return _to_detail(db, _get_review(db, current_user, review_id))


@router.get(
    "/{review_id}/extraction/export",
    summary="导出抽取表 CSV（B4-3）",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}, "description": "带 BOM 的 UTF-8 CSV"}},
)
def export_extraction_csv(
    review_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """导出抽取表为 CSV。

    **必须带 BOM**：中文 Windows 的 Excel 打开无 BOM 的 UTF-8 CSV 会按 GBK 解码，
    整片乱码。文件本身没问题，但用户只会说「导出坏了」。

    文件名走 RFC 5987（`filename*=UTF-8''…`）：中文标题直接放 `filename=` 在
    某些浏览器里会变成乱码或被截断。
    """
    review = _get_review(db, current_user, review_id)
    text = review_export.to_extraction_csv(review)
    record_audit(
        db,
        action=AuditAction.review_export,
        actor=current_user,
        target_type="review",
        target_id=review.id,
        detail={"format": "csv", "table": "extraction", "chars": len(text)},
        request=request,
    )
    name = quote(review_export.csv_filename(review))
    return Response(
        content=text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            # 只给 filename* 不够：老客户端/部分下载器只读 filename
            "Content-Disposition": f"attachment; filename=extraction.csv; filename*=UTF-8''{name}"
        },
    )


@router.put(
    "/{review_id}/sections/{index}",
    response_model=SectionUpdateResult,
    summary="保存一节正文（B4-5）",
)
def update_review_section(
    review_id: uuid.UUID,
    index: int,
    payload: SectionUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SectionUpdateResult:
    """改一节正文。**序号从 0 开始**（与 `detail.sections` 数组下标一致）。

    带 `revision` 时做乐观锁：两个标签页改同一节，后保存的返回 409，
    而不是静默覆盖。改完之后引用校验与论断审计**重算** —— 删掉一句带 `[K3]`
    的话，「可溯源率」的分母就变了，不重算的话界面上的数字统计的是
    一份已经不存在的文本。
    """
    review = _get_review(db, current_user, review_id)
    section = review_edit.update_section(
        db,
        review=review,
        editor=current_user,
        index=index,
        content=payload.content,
        expected_revision=payload.revision,
    )
    check_raw = (review.content or {}).get("citation_check") or {}
    check = CitationCheckPublic.model_validate(check_raw) if check_raw else CitationCheckPublic(
        total_citations=0, traceable_citations=0, traceable_rate=None, untraceable_sections=0
    )
    record_audit(
        db,
        action=AuditAction.review_section_edit,
        actor=current_user,
        target_type="review",
        target_id=review.id,
        detail={
            "index": index,
            "heading": section.get("heading"),
            "revision": section.get("revision"),
            # 只记长度与引用数，不记正文：正文很长，且本来就在 reviews.content 里
            "chars": len(str(section.get("content") or "")),
            "citations": len(section.get("citations") or []),
            "out_of_scope": len(section.get("out_of_scope_keys") or []),
        },
        request=request,
    )
    return SectionUpdateResult(
        section=ReviewSection(
            heading=str(section.get("heading") or ""),
            content=str(section.get("content") or ""),
            citations=_str_list(section.get("citations")),
            used_documents=_section_sources(section),
            out_of_scope_keys=_str_list(section.get("out_of_scope_keys")),
            row_pool=_int_list(section.get("row_pool")),
            revision=int(section.get("revision") or 1),
        ),
        revision=int(section.get("revision") or 1),
        citation_check=check,
        traceable_rate=review.traceable_rate,
    )


@router.put(
    "/{review_id}",
    response_model=ReviewDetail,
    summary="整篇保存（B4-7）",
)
def update_review_document(
    review_id: uuid.UUID,
    payload: ReviewDocumentUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReviewDetail:
    """改整篇：标题、每节标题与正文、研究空白、时间线，以及节本身的增删重排。

    ## `sections` 是完整的新状态，不是补丁

    缺的节视为删除。前端不用区分「改 / 删 / 加」三种请求 —— 数组本身就是答案。

    ## 两个版本号各管一段

    - `payload.revision`（整篇 `doc_revision`）：本接口的乐观锁。不一致返回 409。
    - 每节自己的 `revision`：`sections` 里**不需要**传，服务端按 `old_index`
      找到旧节后 +1。它只给节级端点（B4-5）用。

    ## 保存前会留一版快照

    改坏了能回滚（`GET /{id}/versions` + 回滚接口）。保留最近 20 版。
    """
    review = _get_review(db, current_user, review_id)
    before_title = review.title
    before_sections = len(((review.content or {}).get("sections") or []))
    content = review_document.update_document(
        db,
        review=review,
        editor=current_user,
        title=payload.title,
        sections=payload.sections,
        research_gaps=payload.research_gaps,
        timeline=payload.timeline,
        expected_revision=payload.revision,
    )
    record_audit(
        db,
        action=AuditAction.review_document_edit,
        actor=current_user,
        target_type="review",
        target_id=review.id,
        detail={
            "doc_revision": content.get("doc_revision"),
            "sections_before": before_sections,
            "sections_after": len(content.get("sections") or []),
            "title_changed": before_title != review.title,
            # 只记长度与数量，不记正文：正文本来就在 reviews.content 里
            "chars": sum(
                len(str(item.get("content") or "")) for item in content.get("sections") or []
            ),
            "citations": review.citation_total,
        },
        request=request,
    )
    return _to_detail(db, review)


@router.get(
    "/{review_id}/versions",
    response_model=ReviewVersionPage,
    summary="整篇版本历史（B4-7）",
)
def list_review_versions(
    review_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReviewVersionPage:
    """版本历史，新→旧。只有整篇保存与回滚会建版（节级微调不建，理由见服务层注释）。"""
    review = _get_review(db, current_user, review_id)
    items = review_document.list_versions(db, review)
    return ReviewVersionPage(
        items=[ReviewVersionPublic.model_validate(item) for item in items],
        total=len(items),
        max_versions=review_document.MAX_VERSIONS,
    )


@router.post(
    "/{review_id}/versions/{version_id}/restore",
    response_model=ReviewDetail,
    summary="回滚到某一版（B4-7）",
)
def restore_review_version(
    review_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReviewDetail:
    """回滚到指定版本。**回滚前会把当前状态也存一版** —— 回滚本身也可能是误操作。"""
    review = _get_review(db, current_user, review_id)
    content = review_document.restore_version(
        db, review=review, editor=current_user, version_id=version_id
    )
    record_audit(
        db,
        action=AuditAction.review_version_restore,
        actor=current_user,
        target_type="review",
        target_id=review.id,
        detail={
            "version_id": str(version_id),
            "doc_revision": content.get("doc_revision"),
            "sections": len(content.get("sections") or []),
        },
        request=request,
    )
    return _to_detail(db, review)


@router.get(
    "/extraction/targets",
    response_model=list[ExcerptTarget],
    summary="这段摘录能投进哪些综述的哪几格（A2）",
)
def list_excerpt_targets(
    document_id: uuid.UUID = Query(description="摘录所属文献"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ExcerptTarget]:
    """列出「这篇文献出现在哪些综述的抽取表里」，以及各自可选维度。

    ## 为什么要先查一遍

    摘录在精读页，抽取表在综述页 —— 中间隔着一个页面。用户点了「→综述表」
    之后得知道**能投到哪**，否则只能让他自己从全部综述里翻。

    只返回**这篇文献确实在表里**的综述：不在表里的投进去会新建一行，
    而那一行的其它格子全是空的，对读者没有价值（抽取表是横向对比用的）。

    ## 维度顺序

    直接沿用表里的 `dimensions` 顺序，不在服务端重排 ——
    用户看到的下拉顺序必须和表格列序一致，否则选的时候要在脑子里做映射。
    """
    rows = review_edit.list_targets(db, viewer=current_user, document_id=document_id)
    return [ExcerptTarget(**row) for row in rows]


@router.post(
    "/extraction/append",
    response_model=ExtractionCellResult,
    summary="把一段摘录追加进抽取表某一格（A2）",
)
def append_excerpt_to_cell(
    payload: ExcerptAppend,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExtractionCellResult:
    """追加而不是覆盖 —— 用户读原文时补一条，不该抹掉模型已抽的内容。

    ## 与 `PATCH /{review_id}/extraction/cells` 的分工

    - 那个是**编辑**：用户在综述页直接改写一格，覆盖语义
    - 这个是**采集**：用户在精读页摘了一句，追加语义

    两条路径共用 `review_edit.update_cell` 做写入，所以长度上限、
    状态推导、审计字段永远一致。

    ## 幂等

    同一段摘录重复提交不会产生「A；A」—— 服务层判定为已存在时直接返回当前状态。
    用户手滑点两下不该在给别人看的表里留下重复句。
    """
    review = _get_review(db, current_user, payload.review_id)
    cell, summary, edits_total = review_edit.append_excerpt(
        db,
        review=review,
        editor=current_user,
        document_id=payload.document_id,
        dimension=payload.dimension,
        excerpt=payload.excerpt,
        note_id=payload.note_id,
    )
    record_audit(
        db,
        action=AuditAction.review_extraction_edit,
        actor=current_user,
        target_type="review",
        target_id=review.id,
        detail={
            "document_id": str(payload.document_id),
            "dimension": payload.dimension,
            "status": cell.get("status"),
            "chars": len(str(cell.get("text") or "")),
            "source": "excerpt",
            "note_id": str(payload.note_id) if payload.note_id else None,
            "edits_total": edits_total,
        },
        request=request,
    )
    return ExtractionCellResult(cell=cell, summary=summary, edits_total=edits_total)


@router.patch(
    "/{review_id}/extraction/cells",
    response_model=ExtractionCellResult,
    summary="改抽取表的一格（B4-2）",
)
def update_extraction_cell(
    review_id: uuid.UUID,
    payload: ExtractionCellUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExtractionCellResult:
    """失焦保存。**没有改动就不记账**（见 `services/review_edit`）。

    状态由服务端推导：非空 → `edited`，空串 → `cleared`。
    用户把一格清空不等于「原文未写」—— 前者是人判断这里不该有内容。
    """
    review = _get_review(db, current_user, review_id)
    cell, summary, edits_total = review_edit.update_cell(
        db,
        review=review,
        editor=current_user,
        document_id=payload.document_id,
        dimension=payload.dimension,
        text=payload.text,
    )
    record_audit(
        db,
        action=AuditAction.review_extraction_edit,
        actor=current_user,
        target_type="review",
        target_id=review.id,
        detail={
            "document_id": str(payload.document_id),
            "dimension": payload.dimension,
            "status": cell.get("status"),
            "chars": len(str(cell.get("text") or "")),
            # 只记状态与长度，不记正文：引用表的正文可能很长，
            # 逐字进审计会让日志表膨胀，且正文本身在 reviews.content 里可查
            "edits_total": edits_total,
        },
        request=request,
    )
    return ExtractionCellResult(cell=cell, summary=summary, edits_total=edits_total)


@router.get(
    "/{review_id}/extraction/edits",
    response_model=ExtractionEditPage,
    summary="抽取表修改记录（B4-2）",
)
def list_extraction_edits(
    review_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=review_edit.MAX_EDITS),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExtractionEditPage:
    """按时间倒序。`total` 单独算 —— 列表有上限，计数不该跟着截断。"""
    review = _get_review(db, current_user, review_id)
    rows = review_edit.list_edits(db, review_id=review.id, limit=limit)
    names: dict[uuid.UUID, str | None] = {}
    items: list[ExtractionEditPublic] = []
    for row in rows:
        if row.editor_id not in names:
            names[row.editor_id] = _owner_display(db, row.editor_id)
        item = ExtractionEditPublic.model_validate(row)
        item.editor_display_name = names[row.editor_id]
        items.append(item)
    return ExtractionEditPage(items=items, total=review_edit.count_edits(db, review.id))


@router.delete("/{review_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除综述")
def delete_review(
    review_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """删除综述。"""
    review = _get_review(db, current_user, review_id, for_modify=True, request=request)
    topic = review.topic
    review_service.delete_review(db, review)

    record_audit(
        db,
        action=AuditAction.review_delete,
        actor=current_user,
        target_type="review",
        target_id=review_id,
        detail={"topic": topic},
        request=request,
    )


@router.get("/meta/model", summary="模型配置状态（前端据此提示是否可生成）")
def get_model_status(current_user: User = Depends(get_current_user)) -> dict:
    """返回模型配置状态与提示词版本，便于前端在未配置时给出可操作指引。"""
    settings = get_settings()
    from app.services import prompts

    return {
        "llm_configured": settings.llm_configured,
        # 真实会调用的模型（LLM_PROVIDERS 第一个），不是旧单模型配置 settings.LLM_MODEL
        "model": default_model_name(),
        "prompt_version": prompts.PROMPT_VERSION,
        "message": (
            "已配置大模型，可生成综述"
            if settings.llm_configured
            else "未配置大模型：请在 .env 中设置 LLM_BASE_URL 与 LLM_MODEL（本地 vLLM/Ollama 的 OpenAI 兼容端点）"
        ),
    }


@router.get(
    "/{review_id}/export",
    summary="导出综述（Word / LaTeX）",
)
def export_review(
    review_id: uuid.UUID,
    request: Request,
    format: str = Query(default="docx", pattern="^(docx|latex)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """把综述导出为 .docx 或 .tex 片段。

    LaTeX 输出是可粘贴进论文的正文片段，不是完整可编译文档——这一点在文件名与
    导出说明里都保持一致，避免使用者误以为拿到的是成品。
    """
    review = _get_review(db, current_user, review_id)

    if format == "latex":
        text = review_export.to_latex(review)
        record_audit(
            db,
            action=AuditAction.review_export,
            actor=current_user,
            target_type="review",
            target_id=review_id,
            detail={"format": "latex", "chars": len(text)},
            request=request,
        )
        return Response(
            content=text,
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": "attachment; filename=review.tex; filename*=UTF-8''review.tex"
            },
        )

    data = review_export.to_docx(review)
    record_audit(
        db,
        action=AuditAction.review_export,
        actor=current_user,
        target_type="review",
        target_id=review_id,
        detail={"format": "docx", "bytes": len(data)},
        request=request,
    )
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": "attachment; filename=review.docx; filename*=UTF-8''review.docx"
        },
    )
