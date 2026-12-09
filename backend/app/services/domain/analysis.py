"""领域分析：把抽取结果落到文档/分块锚点上（FR5.1 / FR5.2 的持久化层）。

关键约束：**所有结果都带 `chunk_id` 与文档级字符区间**，与 RAG 引用锚点一致，
因此前端可以像引用溯源那样「点回原文片段」，人工复核不需要另找上下文。

幂等：同一次分析会先清除该文献既有的参数/缺陷记录再写入，
保证「重新分析」不会产生重复行（唯一索引同时兜底）。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit import AuditAction
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.models.domain import EXTRACTOR_VERSION, DefectAnnotation, ProcessParameter
from app.models.user import User
from app.services import chunking
from app.services.audit import record_audit
from app.services.domain import defects as defect_service
from app.services.domain import extraction

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ChunkAnalysis:
    """单个分块的分析结果（含文档级偏移）。"""

    chunk: DocumentChunk
    parameters: list[extraction.ParameterHit] = field(default_factory=list)
    defect_hits: list[defect_service.DefectHit] = field(default_factory=list)
    materials: list[extraction.TermHit] = field(default_factory=list)
    processes: list[extraction.TermHit] = field(default_factory=list)
    properties: list[extraction.PropertyHit] = field(default_factory=list)


def document_chunks(db: Session, document: Document) -> list[DocumentChunk]:
    """取文献分块（缺则先按既有策略补建）。

    公开包装是给「非材料本体」的建图路径用的：金融建图不需要跑材料抽取，
    但仍需要分块文本与锚点。改名不改行为，材料路径继续走 `_chunks`。
    """
    return _chunks(db, document)


def _chunks(db: Session, document: Document) -> list[DocumentChunk]:
    """取文献分块；没有分块时先按既有分块策略补建（保证锚点可回溯）。"""
    rows = chunking.list_chunks(db, document.id, limit=1000)
    if not rows:
        chunking.build_chunks(db, document)
        rows = chunking.list_chunks(db, document.id, limit=1000)
    return list(rows)


def analyze_document_text(text: str) -> dict[str, Any]:
    """对一段文本做完整领域分析（供分块级复用与单测）。"""
    return {
        "parameters": extraction.extract_parameters(text),
        "defects": defect_service.find_defects(text),
        "materials": extraction.find_materials(text),
        "processes": extraction.find_processes(text),
        "properties": extraction.extract_properties(text),
    }


def analyze_document(db: Session, document: Document) -> tuple[list[ChunkAnalysis], int]:
    """分析单篇文献并落库，返回 (分块分析结果, 写入的参数条数)。"""
    chunk_rows = _chunks(db, document)

    # 幂等重建：先清理旧记录（避免文本变化后残留旧锚点）
    db.query(ProcessParameter).filter(ProcessParameter.document_id == document.id).delete()
    db.query(DefectAnnotation).filter(DefectAnnotation.document_id == document.id).delete()
    db.flush()

    analyses: list[ChunkAnalysis] = []
    parameter_rows = 0
    # 分块之间存在重叠区（CHUNK_OVERLAP），同一段文字可能落在两个分块里，
    # 换算到文档级字符区间后会完全相同 → 必须按锚点去重，否则会撞唯一索引、也会虚增计数。
    seen_parameters: set[tuple[str, int, int]] = set()
    seen_defects: set[tuple[str, int]] = set()

    for chunk in chunk_rows:
        analysis = ChunkAnalysis(
            chunk=chunk,
            parameters=extraction.extract_parameters(chunk.text),
            defect_hits=defect_service.find_defects(chunk.text),
            materials=extraction.find_materials(chunk.text),
            processes=extraction.find_processes(chunk.text),
            properties=extraction.extract_properties(chunk.text),
        )
        analyses.append(analysis)

        chunk_materials = list(dict.fromkeys(hit.canonical for hit in analysis.materials))
        for hit in analysis.parameters:
            key = (hit.canonical, chunk.char_start + hit.char_start, chunk.char_start + hit.char_end)
            if key in seen_parameters:
                continue
            seen_parameters.add(key)
            db.add(
                ProcessParameter(
                    document_id=document.id,
                    chunk_id=chunk.id,
                    owner_id=document.owner_id,
                    canonical=hit.canonical,
                    raw_term=hit.raw_term,
                    raw_text=hit.raw_text[:512] if hit.raw_text else None,
                    unit=hit.unit,
                    value_min=hit.value_min,
                    value_max=hit.value_max,
                    is_range=hit.is_range,
                    qualifier=hit.qualifier,
                    text_value=hit.text_value,
                    materials=chunk_materials,
                    confidence=hit.confidence,
                    outlier=hit.outlier,
                    char_start=key[1],
                    char_end=key[2],
                    sentence=hit.sentence,
                    sentence_start=chunk.char_start + hit.sentence_start,
                    ext_version=EXTRACTOR_VERSION,
                )
            )
            parameter_rows += 1

        for hit in analysis.defect_hits:
            defect_key = (hit.canonical, chunk.char_start + hit.char_start)
            if defect_key in seen_defects:
                continue
            seen_defects.add(defect_key)
            db.add(
                DefectAnnotation(
                    document_id=document.id,
                    chunk_id=chunk.id,
                    canonical=hit.canonical,
                    raw_term=hit.raw_term,
                    category=hit.category,
                    negated=hit.negated,
                    evidence_kind=hit.evidence_kind,
                    confidence=hit.confidence,
                    char_start=defect_key[1],
                    char_end=chunk.char_start + hit.char_end,
                    sentence=hit.sentence,
                    sentence_start=chunk.char_start + hit.sentence_start,
                    ext_version=EXTRACTOR_VERSION,
                )
            )

    db.commit()
    return analyses, parameter_rows


def analyze_documents(
    db: Session,
    documents: list[Document],
    *,
    actor: User | None = None,
    request: Request | None = None,
) -> dict[str, Any]:
    """批量分析文献并写审计（FR5.1 / FR5.2 的入口）。"""
    parameters = 0
    defects = 0
    for document in documents:
        analyses, parameter_rows = analyze_document(db, document)
        parameters += parameter_rows
        defects += sum(len(item.defect_hits) for item in analyses)

    if actor is not None:
        record_audit(
            db,
            action=AuditAction.parameter_extract,
            actor=actor,
            target_type="domain",
            reason=f"分析 {len(documents)} 篇文献",
            detail={"documents": len(documents), "parameters": parameters, "defects": defects},
            request=request,
        )
    return {"documents": len(documents), "parameters": parameters, "defects": defects}


def _parameter_statement(
    *,
    document_id: uuid.UUID | None = None,
    canonical: str | None = None,
    min_confidence: float = 0.0,
    outliers_only: bool = False,
):
    """参数查询的**筛选条件**（不含分页）。

    抽出来是为了让「取一页」和「数总数」用**同一套** where ——
    两边各写一遍的话，加了新筛选项只改一处，分页就会算错总数
    （总数 577、页码却只到 3）。这类错很难在界面上看出来。
    """
    statement = select(ProcessParameter).where(ProcessParameter.confidence >= min_confidence)
    if document_id is not None:
        statement = statement.where(ProcessParameter.document_id == document_id)
    if canonical:
        statement = statement.where(ProcessParameter.canonical == canonical)
    if outliers_only:
        statement = statement.where(ProcessParameter.outlier.is_(True))
    return statement


def list_parameters(
    db: Session,
    *,
    document_id: uuid.UUID | None = None,
    canonical: str | None = None,
    min_confidence: float = 0.0,
    outliers_only: bool = False,
    offset: int = 0,
    limit: int = 200,
) -> list[ProcessParameter]:
    """查询参数抽取结果（供人工抽检与前端展示）。

    `offset` 是 2026-12-09 加的（`/domain` 400 行表格分页）。加之前只有一个
    `limit`，而 `ProcessParameter` 实测有 **577 行** —— 前端写死 `limit: 200`，
    等于 **377 条数据界面根本看不到**，不是慢，是不可达。

    排序必须**确定**：`created_at` 有大量同值（同一批抽取写库），
    只按它排会让不同页之间出现重复/漏行。所以补 `id` 做二级键。
    """
    statement = _parameter_statement(
        document_id=document_id,
        canonical=canonical,
        min_confidence=min_confidence,
        outliers_only=outliers_only,
    )
    return list(
        db.scalars(
            statement.order_by(
                ProcessParameter.created_at.desc(), ProcessParameter.id
            )
            .offset(max(0, offset))
            .limit(limit)
        ).all()
    )


def count_parameters(
    db: Session,
    *,
    document_id: uuid.UUID | None = None,
    canonical: str | None = None,
    min_confidence: float = 0.0,
    outliers_only: bool = False,
) -> int:
    """符合筛选条件的参数总数（分页器用）。与 `list_parameters` 共用 where。"""
    statement = _parameter_statement(
        document_id=document_id,
        canonical=canonical,
        min_confidence=min_confidence,
        outliers_only=outliers_only,
    )
    return int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)


def _defect_statement(
    *,
    document_id: uuid.UUID | None = None,
    canonical: str | None = None,
    evidence_kind: str | None = None,
):
    """缺陷查询的筛选条件（不含分页），理由同 `_parameter_statement`。"""
    statement = select(DefectAnnotation)
    if document_id is not None:
        statement = statement.where(DefectAnnotation.document_id == document_id)
    if canonical:
        statement = statement.where(DefectAnnotation.canonical == canonical)
    if evidence_kind:
        statement = statement.where(DefectAnnotation.evidence_kind == evidence_kind)
    return statement


def list_defects(
    db: Session,
    *,
    document_id: uuid.UUID | None = None,
    canonical: str | None = None,
    evidence_kind: str | None = None,
    offset: int = 0,
    limit: int = 200,
) -> list[DefectAnnotation]:
    """查询缺陷标注。

    `offset` 同 `list_parameters`：`DefectAnnotation` 实测 **349 行**，
    原先写死 `limit: 200` 让 149 条不可达。
    """
    statement = _defect_statement(
        document_id=document_id, canonical=canonical, evidence_kind=evidence_kind
    )
    return list(
        db.scalars(
            statement.order_by(
                DefectAnnotation.created_at.desc(), DefectAnnotation.id
            )
            .offset(max(0, offset))
            .limit(limit)
        ).all()
    )


def count_defects(
    db: Session,
    *,
    document_id: uuid.UUID | None = None,
    canonical: str | None = None,
    evidence_kind: str | None = None,
) -> int:
    """符合筛选条件的缺陷总数（分页器用）。"""
    statement = _defect_statement(
        document_id=document_id, canonical=canonical, evidence_kind=evidence_kind
    )
    return int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)


def parameter_quality(db: Session) -> dict[str, Any]:
    """抽取质量概览（人工抽检时的抓手：低置信度与越界值优先复核）。"""
    rows = list(db.scalars(select(ProcessParameter)).all())
    total = len(rows)
    with_value = sum(1 for row in rows if row.value_min is not None or row.text_value is not None)
    outliers = [row for row in rows if row.outlier]
    low_confidence = [row for row in rows if row.confidence < 0.6]
    return {
        "total": total,
        "with_value": with_value,
        "with_value_rate": None if total == 0 else round(with_value / total, 4),
        "outliers": len(outliers),
        "low_confidence": len(low_confidence),
        "note": "越界值与低置信度条目建议优先人工复核（PDF 文本层质量直接影响召回）",
    }


__all__ = [
    "ChunkAnalysis",
    "analyze_document",
    "analyze_document_text",
    "analyze_documents",
    "list_defects",
    "list_parameters",
    "parameter_quality",
]
