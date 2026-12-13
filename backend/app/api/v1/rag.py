"""RAG 片段检索与分块接口（FR2.3 全文检索基础 / FR2.5 引用来源）。

当前检索后端为 `keyword`（子串匹配 + 词频打分）；
BM25 + 向量混合检索需 OpenSearch + pgvector（Docker 环境，见风险 R28），
`/rag/capabilities` 会如实告知前端当前能力与缺口，避免让人误以为已具备混合检索。
"""

import logging
import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.audit import AuditAction
from app.models.user import User
from app.schemas.rag import (
    ChunkListResponse,
    ChunkPublic,
    RagCapability,
    RagSearchRequest,
    RagSearchResponse,
    ReindexResponse,
)
from app.services import chunking, library, query_expansion, rag
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/rag", tags=["RAG 检索与分块"])


@router.get("/capabilities", response_model=RagCapability, summary="检索与分块能力说明")
def get_capabilities(_user: User = Depends(get_current_user)) -> RagCapability:
    """如实说明当前检索能力，避免把关键词检索包装成混合检索。"""
    settings = get_settings()
    # 读实际生效的后端而非原始配置：配置了未实现的后端但被降级时，
    # 对外披露的必须是 keyword，否则能力说明与实际行为不符。
    backend = settings.effective_retrieval_backend
    degraded = settings.RETRIEVAL_BACKEND != backend
    return RagCapability(
        backend=backend,
        keyword_search=True,
        vector_search=False,
        hybrid_search=False,
        notes=(
            "当前为关键词后端（子串匹配 + 词频打分），提供全文检索、字段组合过滤与可定位片段；"
            "候选集按「词项区分度加权命中数」排序后截断（丢弃命中占比过高的常见词项），"
            "避免常见学术词把长尾相关文献挤在候选窗口之外；"
            "语义检索需要额外部署组件，当前演示环境未启用"
        ),
        chunk_size=settings.CHUNK_SIZE,
        chunk_overlap=settings.CHUNK_OVERLAP,
        extra={
            "snippet_length": settings.RETRIEVAL_SNIPPET_LENGTH,
            "max_query_terms": rag.MAX_QUERY_TERMS,
            "candidate_limit": settings.RETRIEVAL_CANDIDATE_LIMIT,
            "common_term_ratio": settings.RETRIEVAL_COMMON_TERM_RATIO,
            "common_term_min_corpus": settings.RETRIEVAL_COMMON_TERM_MIN_CORPUS,
            "configured_backend": settings.RETRIEVAL_BACKEND,
            "degraded": degraded,
        },
    )


@router.post("/search", response_model=RagSearchResponse, summary="片段级检索（可溯源）")
def search_chunks(
    payload: RagSearchRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RagSearchResponse:
    """按关键词检索可见范围内的文献片段，返回带字符区间的可定位片段。

    走 `query_expansion.search_with_expansion` 而非直接 `rag.search_chunks`：
    语料以英文为主时，纯中文查询经 bigram 切分后几乎命中不到内容
    （实测「扫描速度对孔隙率有什么影响」直连 search_chunks 返回 0 条），
    必须经领域词表映射为英文检索词才能召回。
    """
    hits, expansion = query_expansion.search_with_expansion(
        db,
        user=current_user,
        query=payload.query,
        document_ids=payload.document_ids or None,
        tag=payload.tag,
        project_id=payload.project_id,
        year=payload.year,
        limit=payload.limit,
        allow_expansion=payload.allow_expansion,
        # 默认不调大模型：光传 llm_client=None 不够 —— expand_query 的默认 client 就是
        # 真实模型，词典未覆盖的中文查询会真的发一次请求（实测 p95 1.6 s 的主因）。
        # 2026-11-20 起改为显式开关：用户自己勾「深度改写」才走模型路径。
        llm_client=None,
        allow_llm=payload.deep_rewrite,
        # 每篇最多 2 段：检索页是**人看**的列表，他要挑"哪几篇文献相关"。
        # 不去重的话，命中率高的那一篇会把前几名占满（实测中文提问时
        # 唯一那篇中文文献占掉前 3 名），用户以为库里只有 1 篇相关的。
        # QA / 综述**不传**这个参数 —— 模型需要同一篇的多个段落才读得懂。
        max_per_document=2,
    )

    record_audit(
        db,
        action=AuditAction.rag_search,
        actor=current_user,
        target_type="document",
        detail={
            "query": payload.query,
            "limit": payload.limit,
            "hits": len(hits),
            "document_ids": [str(item) for item in payload.document_ids],
            "query_expansion": expansion.as_dict() if expansion is not None else None,
        },
        request=request,
    )

    return RagSearchResponse(
        query=payload.query,
        backend=get_settings().RETRIEVAL_BACKEND,
        total=len(hits),
        query_expansion=expansion.as_dict() if expansion is not None else None,
        items=[
            {
                "citation_key": hit.citation_key,
                "chunk_id": hit.chunk.id,
                "chunk_index": hit.chunk.chunk_index,
                "document_id": hit.document.id,
                "document_title": hit.document.title,
                "authors": list(hit.document.authors or []),
                "year": hit.document.year,
                "venue": hit.document.venue,
                "char_start": hit.chunk.char_start,
                "char_end": hit.chunk.char_end,
                "snippet": hit.snippet,
                "snippet_start": hit.snippet_start,
                "score": hit.score,
                "matched_terms": hit.matched_terms,
            }
            for hit in hits
        ],
    )


@router.get(
    "/documents/{document_id}/chunks", response_model=ChunkListResponse, summary="查看文献分块"
)
def list_document_chunks(
    document_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=500),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChunkListResponse:
    """查看某篇文献的分块（含字符区间与来源），用于核对引用定位是否准确。"""
    document = library.get_visible(db, current_user, document_id)
    chunks = chunking.list_chunks(db, document.id, limit=limit)
    return ChunkListResponse(
        document_id=document.id,
        document_title=document.title,
        source=chunks[0].source if chunks else None,
        count=len(chunks),
        items=[ChunkPublic.model_validate(chunk) for chunk in chunks],
    )


@router.post(
    "/documents/{document_id}/reindex",
    response_model=ReindexResponse,
    summary="重建文献分块（上传新文件或抽取失败后使用）",
)
def reindex_document(
    document_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReindexResponse:
    """重建分块：有 PDF 原文用原文，否则退化为元数据+摘要（来源会如实标注）。"""
    document = library.get_modifiable(db, current_user, document_id)
    count = chunking.build_chunks(db, document)
    if count == 0:
        raise ApiError(422, "NO_CHUNKS", "该文献没有可用于分块的内容（无原文且无摘要）")

    record_audit(
        db,
        action=AuditAction.document_reindex,
        actor=current_user,
        target_type="document",
        target_id=document.id,
        detail={"chunks": count},
        request=request,
    )
    return ReindexResponse(
        document_id=document.id,
        chunks=count,
        message=f"已重建 {count} 个分块（引用定位以字符区间为准）",
    )
