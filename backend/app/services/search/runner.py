"""检索执行服务（FR1.1 / FR1.2 / FR1.4 数据准备）。

执行约定：
- **逐源独立执行、独立记录**：一个关键词组的一次检索会为每个目标源生成一条 SearchRun（共享 batch_id），
  单个源失败不影响其它源，状态如实记为 failed 并保留错误信息；
- 所有返回记录都会写入 SearchHit，并附带可解释的相关性评分与去重标记；
- 字段完整率按源统计（FR1.2 验收指标），计算口径为「非空字段的记录数 / 记录总数」。
"""

import logging
import time
import uuid
from datetime import UTC, datetime

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.audit import AuditAction
from app.models.document import Document, DocumentVisibility
from app.models.search import (
    KeywordGroup,
    SearchHit,
    SearchHitState,
    SearchRun,
    SearchRunStatus,
)
from app.models.user import User
from app.services import chunking, library
from app.services.audit import record_audit
from app.services.metadata.dedup import build_dedup_key, normalize_doi
from app.services.metadata.types import PaperMetadata
from app.services.search import query_builder, scoring
from app.services.sources import SourceError, SourceRecord, get_adapter

logger = logging.getLogger(__name__)

FIELD_KEYS = ("title", "authors", "year", "venue", "doi", "abstract", "url")


def run_group(
    db: Session,
    *,
    group: KeywordGroup,
    actor: User,
    request: Request | None = None,
    sources: list[str] | None = None,
) -> list[SearchRun]:
    """按关键词组对目标源执行检索，返回各源的执行日志。"""
    settings = get_settings()
    targets = list(sources) if sources else list(group.sources or [])
    term_groups = query_builder.build_term_groups(group)
    batch_id = uuid.uuid4()

    runs = [
        _run_one_source(
            db,
            group=group,
            actor=actor,
            source=name,
            batch_id=batch_id,
            term_groups=term_groups,
            limit=settings.SEARCH_MAX_RESULTS_PER_SOURCE,
        )
        for name in targets
    ]

    group.last_run_at = datetime.now(UTC)
    db.commit()

    record_audit(
        db,
        action=AuditAction.search_run,
        actor=actor,
        target_type="keyword_group",
        target_id=group.id,
        detail={
            "batch_id": str(batch_id),
            "query": query_builder.describe_query(group),
            "sources": targets,
            "statuses": {run.source: run.status for run in runs},
            "result_counts": {run.source: run.result_count for run in runs},
        },
        request=request,
    )
    return runs


def _run_one_source(
    db: Session,
    *,
    group: KeywordGroup,
    actor: User,
    source: str,
    batch_id: uuid.UUID,
    term_groups: list[list[str]],
    limit: int,
) -> SearchRun:
    """执行单源检索并落库日志与命中。"""
    run = SearchRun(
        batch_id=batch_id,
        group_id=group.id,
        triggered_by=actor.id,
        source=source,
        query_text="",
        applied_filters={},
        status=SearchRunStatus.failed.value,
        started_at=datetime.now(UTC),
    )
    started = time.perf_counter()
    try:
        adapter = get_adapter(source)
        source_query = query_builder.build_source_query(group, limit=limit)
        run.query_text = adapter.format_query(source_query)
        run.applied_filters = _applied_filters(adapter.META.capabilities, source_query)

        records = adapter.search(source_query)
        db.add(run)
        db.flush()  # 先拿到 run.id，供命中记录外键使用

        run.new_count = _persist_hits(
            db, run=run, group=group, actor=actor, records=records, term_groups=term_groups
        )
        run.result_count = len(records)
        run.field_completeness = _field_completeness(records)
        run.status = SearchRunStatus.success.value
    except SourceError as exc:
        run.status = SearchRunStatus.failed.value
        run.error = f"[{exc.kind}] {exc}"
        logger.warning("检索源执行失败 source=%s error=%s", source, exc)
    except Exception as exc:
        run.status = SearchRunStatus.failed.value
        run.error = f"未预期的错误：{exc}"
        logger.exception("检索源执行出现未预期错误 source=%s", source)
    finally:
        run.duration_ms = int((time.perf_counter() - started) * 1000)
        run.finished_at = datetime.now(UTC)
        db.add(run)
        db.commit()
        db.refresh(run)

    return run


def _applied_filters(capabilities, source_query) -> dict[str, bool]:
    """如实记录哪些过滤条件在该源真正生效（不支持的条件不会被静默忽略）。"""
    return {
        "keywords": bool(capabilities.keywords),
        "booleans": bool(capabilities.booleans),
        "authors": bool(capabilities.authors and source_query.authors),
        "venues": bool(capabilities.venues and source_query.venues),
        "year_range": bool(
            capabilities.year_range and (source_query.year_from or source_query.year_to)
        ),
    }


def _persist_hits(
    db: Session,
    *,
    run: SearchRun,
    group: KeywordGroup,
    actor: User,
    records: list[SourceRecord],
    term_groups: list[list[str]],
) -> int:
    """写入命中记录；同源同批次内按去重键去重（保留得分更高者）。返回新增（库中未存在）条数。"""
    best: dict[str, tuple[SourceRecord, float, str]] = {}
    for record in records:
        dedup_key = build_dedup_key(
            doi=normalize_doi(record.doi), title=record.title, year=record.year
        )
        score, reason = scoring.score_record(
            title=record.title,
            abstract=record.abstract,
            venue=record.venue,
            term_groups=term_groups,
        )
        current = best.get(dedup_key)
        if current is None or score > current[1]:
            best[dedup_key] = (record, score, reason)

    new_count = 0
    for dedup_key, (record, score, reason) in best.items():
        in_library = (
            library.find_owned_duplicate(db, owner_id=actor.id, dedup_key=dedup_key) is not None
        )
        if not in_library:
            new_count += 1
        db.add(
            SearchHit(
                run_id=run.id,
                group_id=group.id,
                source=run.source,
                external_id=record.external_id[:255],
                doi=normalize_doi(record.doi),
                title=record.title[:512],
                authors=list(record.authors),
                year=record.year,
                venue=(record.venue[:512] if record.venue else None),
                abstract=record.abstract,
                url=(record.url[:1024] if record.url else None),
                relevance_score=score,
                score_reason=reason,
                dedup_key=dedup_key,
                library_duplicate=in_library,
                state=SearchHitState.new.value,
            )
        )
    return new_count


def _field_completeness(records: list[SourceRecord]) -> dict[str, float]:
    """统计各字段的非空完整率（FR1.2）。无记录时返回全 0，避免给出无依据的乐观值。"""
    if not records:
        return {key: 0.0 for key in FIELD_KEYS}
    total = len(records)
    result: dict[str, float] = {}
    for key in FIELD_KEYS:
        filled = sum(1 for record in records if _is_filled(getattr(record, key)))
        result[key] = round(filled / total, 4)
    return result


def _is_filled(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, (list, tuple, str)):
        return len(value) > 0
    return True


def import_hits(
    db: Session,
    *,
    actor: User,
    hits: list[SearchHit],
    visibility: DocumentVisibility = DocumentVisibility.private,
    tags: list[str] | None = None,
    request: Request | None = None,
) -> tuple[list[Document], list[SearchHit]]:
    """把命中记录导入文献库，返回 (新建文献, 因重复被跳过的命中)。"""
    created: list[Document] = []
    skipped: list[SearchHit] = []
    created_by_key: dict[str, Document] = {}

    for hit in hits:
        dedup_key = build_dedup_key(doi=normalize_doi(hit.doi), title=hit.title, year=hit.year)
        # 同一批次内先去重（会话关闭 autoflush，需显式比对已建对象）
        already = dedup_key in created_by_key or (
            library.find_owned_duplicate(db, owner_id=actor.id, dedup_key=dedup_key) is not None
        )
        if already:
            hit.library_duplicate = True
            skipped.append(hit)
            continue

        metadata = PaperMetadata(
            title=hit.title,
            authors=list(hit.authors or []),
            year=hit.year,
            venue=hit.venue,
            doi=hit.doi,
            abstract=hit.abstract,
            keywords=[],
            url=hit.url,
            confidence=0.9,  # 来自权威源的结构化记录
        ).cleaned()

        document = library.build_document(
            owner=actor,
            metadata=metadata,
            source_type="doi" if hit.doi else "link",
            visibility=visibility.value,
            tags=tags or [],
        )
        db.add(document)
        created.append(document)
        created_by_key[dedup_key] = document

    db.commit()

    for document in created:
        db.refresh(document)
        record_audit(
            db,
            action=AuditAction.document_create,
            actor=actor,
            target_type="document",
            target_id=document.id,
            detail={"title": document.title, "origin": "search_hit"},
            request=request,
        )
    record_audit(
        db,
        action=AuditAction.search_import,
        actor=actor,
        target_type="search_hit",
        detail={"created": len(created), "skipped": len(skipped)},
        request=request,
    )

    skipped_ids = {hit.id for hit in skipped}
    for hit in hits:
        if hit.id in skipped_ids:
            continue
        document = created_by_key.get(
            build_dedup_key(doi=normalize_doi(hit.doi), title=hit.title, year=hit.year)
        )
        if document is not None:
            hit.state = SearchHitState.imported.value
            hit.document_id = document.id
    db.commit()

    # 导入即建分块，与 library 的全文导入路径（library.py 中的 build_chunks）保持一致。
    # 否则命中记录虽然进了文献库，却因为没有任何 chunk 而永远检索不到 ——
    # 这正是「用了关键词检索却发现新文献答不出来」的根因（2026-11-07 实测 chunks=None）。
    #
    # 每篇文档用 savepoint（begin_nested）单独隔离：
    # - 不用 rollback()：那会回滚整个事务，已成功建块的文档会被一起撤销；
    # - 不能不管：build_chunks 可能在 flush 了一部分 chunk 后才抛错，
    #   这些半截行会被后面的 db.commit() 一起提交，留下「只建了一半分块」的脏数据
    #   （表现为该文献能检索到部分片段但答案不完整，且全程不报错）。
    for document in created:
        try:
            with db.begin_nested():
                chunking.build_chunks(db, document)
        except Exception:
            # savepoint 已自动回滚到进入点，其他文档的成果不受影响
            logger.warning("命中导入后建分块失败：document_id=%s", document.id, exc_info=True)
    db.commit()

    return created, skipped
