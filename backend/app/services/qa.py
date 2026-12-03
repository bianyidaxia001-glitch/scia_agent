"""知识库问答助手（RAG QA）。

设计要点：
- **三种证据来源**：① 用户文献库片段；② 会话内上传的附件片段；③ 联网检索（官方学术接口）
  得到的外部文献摘要。三者统一编号为 [K1..Kn]，引用一律可溯源，且**区分来源**；
- **优先作答而不是推脱**：只要任一来源能支撑结论就必须正面回答；仅当全部来源都无据时才写
  「资料不足」，并说明缺什么。联网检索是兜底路径，避免「库里没有就直接说无法回答」；
- **引用校验**：回答中的 [K编号] 逐条核对注册表，未命中的剔除并如实统计；
- **范围即权限**：文献库检索复用 `rag.search_chunks` 的可见性条件，附件按会话归属校验；
- **会话标题自动生成**：由大模型依据首个问题与回答概括主题，失败时回退为首问截断并如实标注来源；
- 全过程落库（会话 + 消息 + 引用 + 检索参数），可事后复核。
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.audit import AuditAction
from app.models.qa import QAMessage, QASession
from app.models.user import User
from app.services import (
    prompts,
    qa_attachments,
    qa_websearch,
    query_expansion,
    rag,
    storage,
)
from app.services.audit import record_audit
from app.services.citation_audit import audit_answer
from app.services.llm_providers import default_model_name

logger = logging.getLogger(__name__)

# 回答中的引用标记：[K1]、[k2]
_CITATION_RE = re.compile(r"\[K(\d+)\]", re.IGNORECASE)

DEFAULT_TOP_K = 8
MAX_TOP_K = 20
MAX_HISTORY_TURNS = 6
# 纯中文问题需要大模型改写成英文检索词；推理型模型会先消耗推理 token，故放宽上限
AUX_MAX_TOKENS = 2500
ANSWER_MAX_TOKENS = 4000


def _visible_chunk_count(db: Session, actor: User) -> int:
    """当前账号可见范围内已有分块的片段总数（用于「知识库规模」的如实提示）。"""
    from app.models.chunk import DocumentChunk
    from app.models.document import Document
    from app.services import library

    return (
        db.scalar(
            select(func.count())
            .select_from(DocumentChunk)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(library.visible_condition(actor))
        )
        or 0
    )


def create_session(
    db: Session,
    *,
    actor: User,
    title: str | None = None,
    scope: dict[str, Any] | None = None,
) -> QASession:
    """新建问答会话。

    标题与知识范围都**无需用户填写**：标题在首次提问后由大模型依据对话主题自动生成
    （`title_source` 标注 pending/llm/fallback），范围默认覆盖整个可见文献库 + 本轮附件。
    传入 title/scope 时按传入值处理（供 Agent 等程序化调用）。
    """
    clean_scope: dict[str, Any] = {"doc_ids": []}
    if scope:
        doc_ids = scope.get("doc_ids") or []
        if doc_ids:
            clean_scope["doc_ids"] = [str(item) for item in doc_ids]
        if scope.get("tag"):
            clean_scope["tag"] = str(scope["tag"])
        if scope.get("year"):
            clean_scope["year"] = int(scope["year"])

    session = QASession(
        owner_id=actor.id,
        title=(title or "新会话")[:256],
        title_source="fallback" if title else "pending",
        scope=clean_scope,
    )
    db.add(session)
    db.flush()
    record_audit(
        db,
        action=AuditAction.qa_session_create,
        actor=actor,
        target_type="qa_session",
        target_id=session.id,
        reason="新建知识库问答会话",
        detail={"scope": clean_scope},
    )
    db.commit()
    db.refresh(session)
    return session


def list_sessions(db: Session, *, actor: User, limit: int = 50) -> list[QASession]:
    """会话列表（会员仅本人；管理员仅本人，避免看到他人问答内容）。"""
    return list(
        db.scalars(
            select(QASession)
            .where(QASession.owner_id == actor.id)
            .order_by(QASession.updated_at.desc())
            .limit(min(limit, 100))
        ).all()
    )


def get_session(db: Session, *, actor: User, session_id: uuid.UUID) -> QASession:
    """取会话；非本人一律 404（不泄露存在性，含管理员）。"""
    session = db.get(QASession, session_id)
    if session is None or session.owner_id != actor.id:
        raise ApiError(404, "QA_SESSION_NOT_FOUND", "问答会话不存在")
    return session


def list_messages(db: Session, *, session_id: uuid.UUID, limit: int = 200) -> list[QAMessage]:
    """会话消息（按时间正序）。"""
    return list(
        db.scalars(
            select(QAMessage)
            .where(QAMessage.session_id == session_id)
            .order_by(QAMessage.created_at.asc(), QAMessage.role.desc())
            .limit(min(limit, 500))
        ).all()
    )


def delete_session(db: Session, *, actor: User, session_id: uuid.UUID) -> dict[str, Any]:
    """删除会话及其消息与附件（附件文件一并清理，避免孤儿文件）。"""
    session = get_session(db, actor=actor, session_id=session_id)
    attachments = qa_attachments.list_attachments(db, session=session)
    db.query(QAMessage).filter(QAMessage.session_id == session.id).delete()
    db.query(qa_attachments.QAAttachmentChunk).filter(
        qa_attachments.QAAttachmentChunk.session_id == session.id
    ).delete()
    db.query(qa_attachments.QAAttachment).filter(
        qa_attachments.QAAttachment.session_id == session.id
    ).delete()
    record_audit(
        db,
        action=AuditAction.qa_session_delete,
        actor=actor,
        target_type="qa_session",
        target_id=session.id,
        reason=f"删除问答会话「{session.title}」",
        detail={"message_count": session.message_count, "attachment_count": len(attachments)},
    )
    db.delete(session)
    db.commit()
    for attachment in attachments:
        storage.delete(attachment.file_key)
    return {"deleted_session_id": str(session_id), "deleted_attachments": len(attachments)}


def _history_text(messages: list[QAMessage]) -> str:
    """把最近若干轮对话压成纯文本，供多轮追问时保持语境（不含引用编号，避免误导）。"""
    if not messages:
        return ""
    recent: list[str] = []
    for message in messages[-MAX_HISTORY_TURNS * 2 :]:
        role = "用户" if message.role == "user" else "助手"
        text = (message.content or "").strip().replace("\n", " ")
        if len(text) > 300:
            text = text[:300] + "…"
        recent.append(f"{role}：{text}")
    return "此前的对话（仅供理解上下文，论断仍须引用下方片段）：\n" + "\n".join(recent) + "\n\n"


def _resolve_scope_documents(db: Session, *, actor: User, scope: dict[str, Any]) -> list:
    """把会话范围解析为文献集（用于可见性校验与补分块）。"""
    from app.models.document import Document
    from app.services import library

    doc_ids = scope.get("doc_ids") or []
    conditions = [library.visible_condition(actor)]
    if doc_ids:
        parsed: list[uuid.UUID] = []
        for raw in doc_ids:
            try:
                parsed.append(uuid.UUID(str(raw)))
            except (TypeError, ValueError):
                raise ApiError(400, "INVALID_DOC_ID", f"文献 id 不是合法 UUID：{raw}") from None
        conditions.append(Document.id.in_(parsed))
    else:
        if scope.get("tag"):
            from app.services.metadata.dedup import tag_search_pattern

            conditions.append(Document.tags_text.like(tag_search_pattern(str(scope["tag"]))))
        if scope.get("year"):
            conditions.append(Document.year == int(scope["year"]))
        return []
    return list(db.scalars(select(Document).where(*conditions)).all())


def _ensure_recent_chunks(
    db: Session, *, actor: User, scope: dict[str, Any], limit: int = 20
) -> int:
    """为「最近入库且尚无分块」的可见文献补建分块，返回补建文献数。

    仅在全库检索无命中时兜底触发，且**有界**（最多 limit 篇）：避免新上传文献
    因为尚未分块而永远检索不到，同时不把全库分块这类重活塞进一次问答里。
    """
    from app.models.chunk import DocumentChunk
    from app.models.document import Document
    from app.services import library
    from app.services.metadata.dedup import tag_search_pattern

    conditions = [library.visible_condition(actor)]
    if scope.get("tag"):
        conditions.append(Document.tags_text.like(tag_search_pattern(str(scope["tag"]))))
    if scope.get("year"):
        conditions.append(Document.year == int(scope["year"]))
    # 已存在分块的文献直接排除（子查询），只对缺分块的文献动手
    has_chunk = select(DocumentChunk.document_id).where(DocumentChunk.document_id == Document.id)
    conditions.append(~has_chunk.exists())

    pending = list(
        db.scalars(
            select(Document)
            .where(*conditions)
            .order_by(Document.created_at.desc())
            .limit(limit)
        ).all()
    )
    if not pending:
        return 0
    chunking_total = rag.ensure_chunks(db, pending)
    logger.info("问答兜底补建分块：%s 篇文献、%s 个片段", len(pending), chunking_total)
    return len(pending)


# --------------------------------------------------------------------------------------
# 证据块的渲染与合并
# --------------------------------------------------------------------------------------


def _library_block(hit: rag.ChunkHit) -> dict[str, Any]:
    document = hit.document
    return {
        "origin": "library",
        "title": document.title,
        "authors": list(document.authors or []),
        "year": document.year,
        "venue": document.venue,
        "url": document.url,
        "text": hit.chunk.text,
        "chunk_id": str(hit.chunk.id),
        "document_id": str(document.id),
        "chunk_index": hit.chunk.chunk_index,
        "char_start": hit.chunk.char_start,
        "char_end": hit.chunk.char_end,
        "snippet": hit.snippet,
    }


def _attachment_block(hit: qa_attachments.AttachmentHit) -> dict[str, Any]:
    attachment = hit.attachment
    return {
        "origin": "attachment",
        "title": attachment.file_name,
        "authors": [],
        "year": None,
        "venue": "会话附件",
        "url": None,
        "text": hit.chunk.text,
        "chunk_id": str(hit.chunk.id),
        "attachment_id": str(attachment.id),
        "attachment_name": attachment.file_name,
        "chunk_index": hit.chunk.chunk_index,
        "char_start": hit.chunk.char_start,
        "char_end": hit.chunk.char_end,
        "snippet": hit.snippet,
    }


def _web_block(hit: qa_websearch.WebHit) -> dict[str, Any]:
    return {
        "origin": "web",
        "title": hit.title,
        "authors": list(hit.authors),
        "year": hit.year,
        "venue": hit.venue or hit.source_label,
        "url": hit.url,
        "doi": hit.doi,
        "source": hit.source,
        "text": hit.evidence_text,
        "snippet": (hit.abstract or "")[:400] or None,
    }


def _select_scored_blocks(
    library_hits: list[rag.ChunkHit],
    attachment_hits: list[qa_attachments.AttachmentHit],
    limit: int,
) -> list[dict[str, Any]]:
    """把文献库与附件命中按同一打分口径合并取前 limit 条。

    附件保底：用户上传了文件时至少保留 1 个附件片段，避免「上传了文件却因为文献库片段分数更高
    而完全不被引用」——这是用户显式上传的资料，应优先可见。
    """
    library_scored = [(_library_block(hit), hit.score) for hit in library_hits]
    attachment_scored = [(_attachment_block(hit), hit.score) for hit in attachment_hits]
    ranked = sorted(library_scored + attachment_scored, key=lambda item: item[1], reverse=True)

    selected = [block for block, _ in ranked[:limit]]
    if attachment_scored and not any(block["origin"] == "attachment" for block in selected):
        best_attachment = max(attachment_scored, key=lambda item: item[1])[0]
        if selected:
            selected[-1] = best_attachment
        else:
            selected.append(best_attachment)
    return selected


# --------------------------------------------------------------------------------------
# 大模型辅助：联网检索词、会话标题
# --------------------------------------------------------------------------------------


def _derive_web_query(question: str, *, llm_client=None) -> tuple[str, str]:
    """构造联网检索查询串，返回 (查询串, 来源)。

    英文问题直接取拉丁词项（无需额外模型调用）；纯中文问题用大模型改写成英文关键词，
    模型不可用时回退为原问题（检索效果有限，但流程不中断，且来源如实标注）。
    """
    terms = qa_websearch.latin_terms(question)
    if len(terms) >= 2:
        return " ".join(terms[: qa_websearch.MAX_QUERY_TERMS]), "question_terms"

    from app.services.llm import LLMError, chat_json

    try:
        payload, _ = chat_json(
            system=prompts.QA_SEARCH_QUERY_SYSTEM,
            user=prompts.build_qa_search_query_prompt(question=question),
            client=llm_client,
            temperature=0.1,
            max_tokens=AUX_MAX_TOKENS,
        )
    except LLMError as exc:
        logger.info("联网检索词改写不可用（%s），回退为原问题：%s", exc.kind, exc)
        return question.strip(), "question_raw"

    query = str(payload.get("query") or "").strip().replace("\n", " ")
    if not query:
        return question.strip(), "question_raw"
    return query[:200], "llm"


# ---------------- B-2 多轮指代消解 ----------------

# 只在这些指代词出现时才改写：绝大多数提问本身自包含，无脑每次都改写会白烧一次模型调用。
#
# 「其」必须加负向断言：单独一个「其」在中文里极常见且多数不是指代
# （其中 / 其他 / 尤其 / 其实 / 其余 / 其次），实测 4/4 误触发，每次白烧一次模型调用。
# 排除这些固定搭配后，剩下的「其值 / 其参数」才是指代。
_REFERENCE_PATTERN = re.compile(
    r"(它|他们|她们|这个|那个|该[方参工材缺]|上述|前者|后者|这些|那些|此方法|该方法|此法"
    r"|其(?![中他实余它次是]))"
)


def _resolve_reference(
    *,
    question: str,
    history: list[QAMessage] | None,
    llm_client: Any,
) -> tuple[str, bool]:
    """把带指代的追问改写成自包含问题，返回 (用于检索的问题, 是否改写)。

    三道闸门，任一不过就直接返回原问题：
    1. 没有历史或历史不足 2 条 —— 无上下文可消解；
    2. 问题里没有指代词 —— 本来自包含，不必花这次调用；
    3. 模型不可用 —— 静默降级，检索仍按原问题走。

    注意：改写**只影响检索与作答的输入**，用户可见的提问始终是原文（已先落库）。
    """
    from app.services.llm import LLMError, chat_json

    if llm_client is None or not history or len(history) < 2:
        return question, False
    if not _REFERENCE_PATTERN.search(question or ""):
        return question, False

    recent = history[-4:]
    lines: list[str] = []
    for message in recent:
        speaker = "用户" if message.role == "user" else "助手"
        content = re.sub(r"\s+", " ", (message.content or "").strip())
        if content:
            lines.append(f"{speaker}：{content[:200]}")
    if not lines:
        return question, False

    try:
        payload, _ = chat_json(
            system=prompts.QA_RESOLVE_REFERENCE_SYSTEM,
            user=prompts.build_qa_resolve_reference_prompt(
                question=question, history=" / ".join(lines)
            ),
            client=llm_client,
            temperature=0.1,
            max_tokens=AUX_MAX_TOKENS,
        )
    except LLMError as exc:
        logger.info("指代消解不可用（%s），按原问题检索", exc.kind)
        return question, False

    rewritten = re.sub(r"\s+", " ", str(payload.get("question") or "")).strip()
    if not rewritten or len(rewritten) > 200 or rewritten == question:
        return question, False
    return rewritten[:200], True


def _generate_title(question: str, answer: str, *, llm_client=None) -> tuple[str, str]:
    """依据首个问题与回答生成会话标题，返回 (标题, 来源)。"""
    fallback = (question.strip().replace("\n", " ")[:20] or "新会话")

    from app.services.llm import LLMError, chat_json

    try:
        payload, _ = chat_json(
            system=prompts.QA_TITLE_SYSTEM,
            user=prompts.build_qa_title_prompt(question=question, answer=answer),
            client=llm_client,
            temperature=0.3,
            max_tokens=AUX_MAX_TOKENS,
        )
    except LLMError as exc:
        logger.info("会话标题自动生成不可用（%s），回退为首问截断", exc.kind)
        return fallback, "fallback"

    title = str(payload.get("title") or "").strip().replace("\n", " ")[:40]
    if not title:
        return fallback, "fallback"
    return title, "llm"


# --------------------------------------------------------------------------------------
# 证据准备（三源合并）与结果整理
# --------------------------------------------------------------------------------------


@dataclass(slots=True)
class _Evidence:
    """一次问答所依据的全部证据与检索元信息（供一次性作答与流式作答共用）。"""

    blocks: list[dict[str, Any]]
    context: str
    registry: dict[str, dict]
    retrieval: dict[str, Any]
    web_enabled: bool
    question: str
    started: float

    @property
    def has_evidence(self) -> bool:
        return bool(self.blocks)


def _prepare_evidence(
    db: Session,
    *,
    actor: User,
    question: str,
    scope: dict[str, Any],
    limit: int,
    session_id: uuid.UUID | None,
    web_search: bool,
    llm_client,
    web_client,
    started: float,
) -> _Evidence:
    """检索三处证据：① 文献库 ② 会话附件 ③ 库内无据时的联网检索（第一道闸门）。"""
    # 1) 文献库：指定范围先补齐分块（范围有界，代价可控）
    scope_documents = _resolve_scope_documents(db, actor=actor, scope=scope)
    if scope_documents:
        rag.ensure_chunks(db, scope_documents)

    thread_ids = [str(item) for item in (scope.get("doc_ids") or [])]
    doc_id_filter = [uuid.UUID(item) for item in thread_ids] or None
    library_hits, expansion = query_expansion.search_with_expansion(
        db,
        user=actor,
        query=question,
        document_ids=doc_id_filter,
        tag=scope.get("tag"),
        year=scope.get("year"),
        limit=limit,
        llm_client=llm_client,
    )

    auto_chunked = 0
    if not library_hits:
        # 兜底：新入库文献可能尚未分块，导致「永远检索不到」——有界补建后重试一次
        auto_chunked = _ensure_recent_chunks(db, actor=actor, scope=scope)
        if auto_chunked:
            library_hits, retry_expansion = query_expansion.search_with_expansion(
                db,
                user=actor,
                query=question,
                document_ids=doc_id_filter,
                tag=scope.get("tag"),
                year=scope.get("year"),
                limit=limit,
                llm_client=llm_client,
            )
            expansion = retry_expansion or expansion

    # 2) 本轮会话的附件
    attachment_hits: list[qa_attachments.AttachmentHit] = []
    if session_id is not None:
        attachment_hits = qa_attachments.search_attachment_chunks(
            db, session_id=session_id, query=question, limit=limit
        )

    blocks = _select_scored_blocks(library_hits, attachment_hits, limit)

    # 3) 联网兜底（第一道闸门）：库内 + 附件都没有命中时，先联网再作答
    web_enabled = bool(web_search and qa_websearch.configured_sources())
    web_hits: list[qa_websearch.WebHit] = []
    web_attempts: list[dict] = []
    web_query: str | None = None
    web_query_source: str | None = None
    web_rounds = 0

    if web_enabled and not blocks:
        web_query, web_query_source = _derive_web_query(question, llm_client=llm_client)
        web_hits, web_attempts = qa_websearch.web_search(web_query, client=web_client)
        web_rounds = 1
        blocks = [_web_block(hit) for hit in web_hits]

    visible_chunks = _visible_chunk_count(db, actor)
    attachment_chunk_total = (
        qa_attachments.session_chunk_total(db, session_id=session_id)
        if session_id is not None
        else 0
    )

    retrieval: dict[str, Any] = {
        "top_k": limit,
        "mode": "library_keyword",
        "scope": scope,
        "hit_count": len(library_hits),
        "attachment_hit_count": len(attachment_hits),
        "attachment_chunk_total": attachment_chunk_total,
        "visible_chunk_total": visible_chunks,
        "auto_chunked_documents": auto_chunked,
        "web_search_enabled": web_enabled,
        "web_search_rounds": web_rounds,
        "web_query": web_query,
        "web_query_source": web_query_source,
        "web_hit_count": len(web_hits),
        "web_attempts": web_attempts,
        "sources": sorted({block["origin"] for block in blocks}),
        # 跨语言/同义查询扩展的如实记录（未做扩展时为 None）
        "query_expansion": expansion.as_dict() if expansion is not None else None,
    }

    context, registry = prompts.build_qa_context(blocks) if blocks else ("", {})
    return _Evidence(
        blocks=blocks,
        context=context,
        registry=registry,
        retrieval=retrieval,
        web_enabled=web_enabled,
        question=question,
        started=started,
    )


def _append_web_evidence(evidence: _Evidence, *, llm_client, web_client) -> bool:
    """第二道闸门：模型判定资料不足且尚未联网时，联网补充证据。

    返回是否真的补充到了新证据；无论有无命中，检索轮次与逐源明细都会写入 retrieval（如实呈现）。
    """
    query, query_source = _derive_web_query(evidence.question, llm_client=llm_client)
    web_hits, web_attempts = qa_websearch.web_search(query, client=web_client)
    evidence.retrieval.update(
        {
            "web_search_rounds": 2,
            "web_query": query,
            "web_query_source": query_source,
            "web_hit_count": len(web_hits),
            "web_attempts": web_attempts,
        }
    )
    if not web_hits:
        return False

    evidence.blocks = evidence.blocks + [_web_block(hit) for hit in web_hits]
    evidence.context, evidence.registry = prompts.build_qa_context(evidence.blocks)
    evidence.retrieval["sources"] = sorted({block["origin"] for block in evidence.blocks})
    return True


def _finalize(
    evidence: _Evidence,
    payload: dict[str, Any] | None,
    *,
    model_name: str | None,
    answer: str | None = None,
) -> dict[str, Any]:
    """引用校验 + 结构化字段整理，产出对外结果（流式与一次性作答共用）。"""
    retrieval = evidence.retrieval
    registry = evidence.registry
    if payload is None:
        payload = {}

    text = (answer if answer is not None else str(payload.get("answer") or "")).strip()

    # 引用校验：只保留确实存在于注册表的编号，并如实统计剔除数量
    used_keys: list[str] = []
    for key in payload.get("citation_keys") or []:
        text_key = str(key).strip().upper().lstrip("[").rstrip("]")
        if text_key in registry and text_key not in used_keys:
            used_keys.append(text_key)
    for match in _CITATION_RE.finditer(text):
        key = f"K{match.group(1)}"
        if key in registry and key not in used_keys:
            used_keys.append(key)
    dropped = [
        f"K{match.group(1)}"
        for match in _CITATION_RE.finditer(text)
        if f"K{match.group(1)}" not in registry
    ]

    used_keys.sort(key=lambda item: int(item[1:]))
    retrieval["citation_total"] = len(used_keys)
    retrieval["untraceable_marks"] = sorted(set(dropped))
    retrieval["untraceable_count"] = len(set(dropped))

    # ---- 论断级审计（R9，2026-12-03）----
    #
    # 上面只做了「key 是否存在」—— 那查不出最典型的幻觉：
    # **说了一堆但没有引用**。这类句子没有 key 可查，key 级校验完全看不见。
    #
    # 逐句审计的产出只回传「有问题的句子」（orphan / unsupported），
    # 不把整篇答案再传一份。前端据此在具体句子旁标注，而不是整页打一个总分。
    audit = audit_answer(text, registry)
    retrieval["claim_audit"] = audit.as_dict()
    if audit.orphan_sentences or audit.unsupported_sentences:
        logger.info(
            "问答引用审计：%d 句论断，orphan=%d unsupported=%d 可溯源率=%s",
            audit.total_sentences,
            audit.orphan_sentences,
            audit.unsupported_sentences,
            audit.traceable_rate,
        )

    insufficient = bool(payload.get("insufficient"))
    reason = payload.get("insufficient_reason")
    if insufficient and reason:
        text = f"{text}\n\n> 说明：{reason}"

    followups = [str(item).strip() for item in (payload.get("followups") or []) if str(item).strip()]
    supplements = [
        str(item).strip() for item in (payload.get("supplements") or []) if str(item).strip()
    ]

    return {
        "answer": text,
        "citations": [_citation(key, registry[key]) for key in used_keys],
        "insufficient": insufficient,
        "insufficient_reason": str(reason) if reason else None,
        "followups": followups[:3],
        "supplements": supplements[:5],
        "retrieval": retrieval,
        "model": model_name,
        "prompt_version": prompts.QA_PROMPT_VERSION,
        "latency_ms": int((time.perf_counter() - evidence.started) * 1000),
        "error": None,
    }


def _error_result(evidence: _Evidence, *, error: str) -> dict[str, Any]:
    """模型调用失败时的结果：如实报错，不编造内容，检索结果仍保留便于定位问题。"""
    return {
        "answer": "",
        "citations": [],
        "insufficient": False,
        "insufficient_reason": None,
        "followups": [],
        "supplements": [],
        "retrieval": evidence.retrieval,
        "model": None,
        "prompt_version": prompts.QA_PROMPT_VERSION,
        "latency_ms": int((time.perf_counter() - evidence.started) * 1000),
        "error": error,
    }


# --------------------------------------------------------------------------------------
# 问答主流程（一次性作答 / 流式作答）
# --------------------------------------------------------------------------------------


def answer_question(
    db: Session,
    *,
    actor: User,
    question: str,
    scope: dict[str, Any] | None = None,
    top_k: int | None = None,
    history: list[QAMessage] | None = None,
    llm_client=None,
    session_id: uuid.UUID | None = None,
    web_search: bool = True,
    web_client=None,
) -> dict[str, Any]:
    """执行一次 RAG 问答，返回回答与引用溯源（不落库，供会话问答与 Agent 复用）。"""
    from app.services.llm import LLMError, chat_json

    scope = scope or {}
    limit = max(1, min(top_k or DEFAULT_TOP_K, MAX_TOP_K))
    started = time.perf_counter()

    # 多轮追问里的「它 / 这个方法」需要先消解成自包含问题，否则检索拿到的是一句没有主语的句子。
    # 改写失败一律降级为原问题，不阻断作答。
    retrieval_question, reference_rewritten = _resolve_reference(
        question=question, history=history, llm_client=llm_client
    )
    if reference_rewritten:
        # 改写会改变检索输入，排查「同一问题两次召回不同」时这行是关键线索
        logger.debug("多轮指代已消解：%r -> %r", question, retrieval_question)
    evidence = _prepare_evidence(
        db,
        actor=actor,
        question=retrieval_question,
        scope=scope,
        limit=limit,
        session_id=session_id,
        web_search=web_search,
        llm_client=llm_client,
        web_client=web_client,
        started=started,
    )

    # 三种来源都无据 → 如实说明（不调用大模型，不编造）
    if not evidence.has_evidence:
        return _insufficient_result(evidence=evidence, session_id=session_id)

    def _call_model() -> tuple[dict[str, Any], str]:
        return chat_json(
            system=prompts.QA_SYSTEM,
            user=prompts.build_qa_user_prompt(
                question=question,
                context=evidence.context,
                history=_history_text(history or []),
            ),
            client=llm_client,
            temperature=0.2,
            # 推理型模型会先消耗推理 token，显式放宽避免 JSON 被截断
            max_tokens=ANSWER_MAX_TOKENS,
        )

    try:
        payload, model_name = _call_model()
    except LLMError as exc:
        return _error_result(evidence, error=f"{exc.kind}：{exc}")

    # 联网兜底（第二道闸门）：模型判定资料不足且尚未联网时，联网后**重新作答一次**
    should_try_web = (
        bool(payload.get("insufficient"))
        and evidence.web_enabled
        and evidence.retrieval["web_search_rounds"] == 0
    )
    if should_try_web and _append_web_evidence(
        evidence, llm_client=llm_client, web_client=web_client
    ):
        try:
            payload, model_name = _call_model()
        except LLMError as exc:
            return _error_result(evidence, error=f"{exc.kind}：{exc}")

    return _finalize(evidence, payload, model_name=model_name)


def answer_question_stream(
    db: Session,
    *,
    actor: User,
    question: str,
    scope: dict[str, Any] | None = None,
    top_k: int | None = None,
    history: list[QAMessage] | None = None,
    llm_client=None,
    session_id: uuid.UUID | None = None,
    web_search: bool = True,
    web_client=None,
) -> Iterator[dict[str, Any]]:
    """流式版问答：先持续产出文本增量，最后产出完整结果（含引用与检索元信息）。

    事件类型：
    - `{"type": "delta", "text": ...}`：回答正文增量（前端边收边显示）；
    - `{"type": "status", "message": ..., "reset": bool}`：中间态提示（如「已联网补充检索，重新作答中」），
      `reset=True` 表示此前流出的正文作废，前端应清空气泡再继续接收；
    - `{"type": "result", "result": {...}}`：与 `answer_question` 完全一致的最终结果。

    实现要点：模型仍以 JSON 输出（保留引用/建议等结构化字段），后端从增量里提取 `answer` 正文后再下发，
    因此前端收到的是纯文本增量而不是 JSON 片段；证据准备与结果整理与一次性作答共用同一套逻辑。
    """
    from app.services.llm import (
        LLMError,
        chat_stream,
        extract_partial_answer,
        parse_json_content,
    )

    scope = scope or {}
    limit = max(1, min(top_k or DEFAULT_TOP_K, MAX_TOP_K))
    started = time.perf_counter()

    # 多轮追问里的「它 / 这个方法」需要先消解成自包含问题，否则检索拿到的是一句没有主语的句子。
    # 改写失败一律降级为原问题，不阻断作答。
    retrieval_question, reference_rewritten = _resolve_reference(
        question=question, history=history, llm_client=llm_client
    )
    if reference_rewritten:
        # 改写会改变检索输入，排查「同一问题两次召回不同」时这行是关键线索
        logger.debug("多轮指代已消解：%r -> %r", question, retrieval_question)
    evidence = _prepare_evidence(
        db,
        actor=actor,
        question=retrieval_question,
        scope=scope,
        limit=limit,
        session_id=session_id,
        web_search=web_search,
        llm_client=llm_client,
        web_client=web_client,
        started=started,
    )

    # 三种来源都无据 → 直接给出「资料不足」的结果（不调用大模型）
    if not evidence.has_evidence:
        yield {
            "type": "result",
            "result": _insufficient_result(evidence=evidence, session_id=session_id),
        }
        return

    prompt_user = prompts.build_qa_user_prompt(
        question=question,
        context=evidence.context,
        history=_history_text(history or []),
    )
    buffer: list[str] = []

    def _pump() -> Iterator[str]:
        """产出一轮作答的正文增量，并把原始输出累积到 buffer 供最终解析。"""
        emitted = ""
        for chunk in chat_stream(
            system=prompts.QA_SYSTEM,
            user=prompt_user,
            client=llm_client,
            temperature=0.2,
            max_tokens=ANSWER_MAX_TOKENS,
        ):
            buffer.append(chunk)
            current = extract_partial_answer("".join(buffer))
            if len(current) > len(emitted):
                delta = current[len(emitted) :]
                emitted = current
                yield delta

    while True:
        buffer.clear()
        try:
            for delta in _pump():
                yield {"type": "delta", "text": delta}
            payload = parse_json_content("".join(buffer))
        except LLMError as exc:
            yield {"type": "result", "result": _error_result(evidence, error=f"{exc.kind}：{exc}")}
            return

        # 联网兜底（第二道闸门）：模型判定资料不足且尚未联网时，联网后**重新作答一次**
        should_try_web = (
            bool(payload.get("insufficient"))
            and evidence.web_enabled
            and evidence.retrieval["web_search_rounds"] == 0
        )
        if should_try_web and _append_web_evidence(
            evidence, llm_client=llm_client, web_client=web_client
        ):
            yield {
                "type": "status",
                "message": "依据不足，已联网补充检索，重新作答中…",
                "reset": True,
            }
            prompt_user = prompts.build_qa_user_prompt(
                question=question,
                context=evidence.context,
                history=_history_text(history or []),
            )
            continue
        break

    yield {
        "type": "result",
        "result": _finalize(
            evidence,
            payload,
            model_name=get_settings().LLM_MODEL or None,
        ),
    }


def _citation(key: str, entry: dict[str, Any]) -> dict[str, Any]:
    """把注册表条目整理为对外引用结构（保留来源类型与可回溯坐标）。"""
    return {
        "key": key,
        "origin": entry["origin"],
        "chunk_id": entry["chunk_id"],
        "document_id": entry["document_id"],
        "document_title": entry["document_title"],
        "attachment_id": entry["attachment_id"],
        "attachment_name": entry["attachment_name"],
        "authors": entry["authors"],
        "year": entry["year"],
        "venue": entry["venue"],
        "url": entry["url"],
        "doi": entry["doi"],
        "source": entry["source"],
        "chunk_index": entry["chunk_index"],
        "char_start": entry["char_start"],
        "char_end": entry["char_end"],
        "snippet": entry["snippet"],
    }


def _insufficient_result(
    *,
    evidence: _Evidence,
    session_id: uuid.UUID | None,
) -> dict[str, Any]:
    """三种来源均无命中时的如实回答（不调用大模型）。"""
    retrieval = evidence.retrieval
    started = evidence.started
    attachment_chunk_total = int(retrieval.get("attachment_chunk_total") or 0)
    visible_chunks = int(retrieval.get("visible_chunk_total") or 0)
    web_enabled = bool(retrieval.get("web_search_enabled"))
    web_attempts = list(retrieval.get("web_attempts") or [])

    sources = ["当前可见文献库"]
    if session_id is not None and attachment_chunk_total > 0:
        sources.append("本轮上传的附件")
    if web_enabled:
        sources.append("联网官方学术检索")
    joined = "、".join(sources)

    lines = [
        f"**资料不足**：在{joined}中均未检索到与问题相关的片段。",
        "",
        (
            "可尝试：① 换用更具体的术语（如材料牌号、工艺名称、缺陷名称）；"
            "② 上传相关文件（PDF / 文本）后针对该文件提问；"
            "③ 在「文献库」补充上传相关文献。"
        ),
    ]
    if web_enabled and web_attempts and all(item.get("status") != "ok" for item in web_attempts):
        reasons = "；".join(
            f"{item.get('source')}：{item.get('reason')}" for item in web_attempts
        )
        lines.append(f"\n> 联网检索未成功（已如实记录）：{reasons}")
    if session_id is not None and attachment_chunk_total == 0 and visible_chunks == 0:
        lines.append("\n提示：你当前可见的文献尚未建立文本分块，可先在「文献库」重建索引后再提问。")

    return {
        "answer": "\n".join(lines),
        "citations": [],
        "insufficient": True,
        "insufficient_reason": "所有来源均无匹配片段",
        "followups": [],
        "supplements": [],
        "retrieval": retrieval,
        "model": None,
        "prompt_version": prompts.QA_PROMPT_VERSION,
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "error": None,
    }


def ask(
    db: Session,
    *,
    actor: User,
    session: QASession,
    question: str,
    top_k: int | None = None,
    scope_override: dict[str, Any] | None = None,
    llm_client=None,
    web_search: bool = True,
) -> tuple[QAMessage, QAMessage]:
    """在会话中提问：落库用户消息 + 助手回答，返回 (用户消息, 助手消息)。"""
    history = list_messages(db, session_id=session.id)
    scope = scope_override if scope_override is not None else dict(session.scope or {})

    result = answer_question(
        db,
        actor=actor,
        question=question,
        scope=scope,
        top_k=top_k,
        history=history,
        llm_client=llm_client,
        session_id=session.id,
        web_search=web_search,
    )

    user_message = _new_user_message(session=session, question=question, scope=scope)
    db.add(user_message)
    assistant_message = _new_assistant_message(session=session, result=result)
    db.add(assistant_message)
    session.message_count = (session.message_count or 0) + 2

    # 会话标题：首次提问后由大模型依据对话主题自动生成（无需用户填写）
    if session.title_source == "pending":
        title, title_source = _generate_title(question, result["answer"], llm_client=llm_client)
        session.title = title
        session.title_source = title_source

    db.flush()
    _record_ask_audit(db, actor=actor, session=session, question=question, result=result)
    db.commit()
    db.refresh(user_message)
    db.refresh(assistant_message)
    return user_message, assistant_message


def ask_stream(
    db: Session,
    *,
    actor: User,
    session: QASession,
    question: str,
    top_k: int | None = None,
    scope_override: dict[str, Any] | None = None,
    llm_client=None,
    web_search: bool = True,
) -> Iterator[dict[str, Any]]:
    """在会话中流式提问，产出前端可直接消费的事件流。

    事件顺序：`user`（**先把用户消息落库下发**，因此「提问气泡立刻出现」不是前端假象，
    中途断开也已保存）→ `delta`* →（必要时 `status`）→ `done` →（`title`，标题由 AI 生成后补发）。
    """
    history = list_messages(db, session_id=session.id)
    scope = scope_override if scope_override is not None else dict(session.scope or {})

    user_message = _new_user_message(session=session, question=question, scope=scope)
    db.add(user_message)
    session.message_count = (session.message_count or 0) + 1
    db.commit()
    db.refresh(user_message)
    yield {"type": "user", "session": session, "user_message": user_message}

    result: dict[str, Any] | None = None
    for event in answer_question_stream(
        db,
        actor=actor,
        question=question,
        scope=scope,
        top_k=top_k,
        history=history,
        llm_client=llm_client,
        session_id=session.id,
        web_search=web_search,
    ):
        if event["type"] == "result":
            result = event["result"]
        else:
            yield event

    if result is None:  # pragma: no cover - answer_question_stream 必然产出 result
        raise RuntimeError("流式问答未产出结果")

    assistant_message = _new_assistant_message(session=session, result=result)
    db.add(assistant_message)
    session.message_count = (session.message_count or 0) + 1
    db.flush()
    _record_ask_audit(db, actor=actor, session=session, question=question, result=result)
    db.commit()
    db.refresh(assistant_message)
    yield {"type": "done", "session": session, "assistant_message": assistant_message}

    # 标题生成放在回答交付之后：不阻塞首字输出，生成完成后单独补发 title 事件
    if session.title_source == "pending":
        title, title_source = _generate_title(question, result["answer"], llm_client=llm_client)
        session.title = title
        session.title_source = title_source
        db.commit()
        yield {"type": "title", "session": session}


def _new_user_message(*, session: QASession, question: str, scope: dict[str, Any]) -> QAMessage:
    """构造（未落库的）用户消息。"""
    return QAMessage(
        session_id=session.id,
        role="user",
        content=question,
        citations=[],
        retrieval={"scope": scope},
    )


def _new_assistant_message(*, session: QASession, result: dict[str, Any]) -> QAMessage:
    """把问答结果构造为（未落库的）助手消息。"""
    return QAMessage(
        session_id=session.id,
        role="assistant",
        content=result["answer"],
        citations=result["citations"],
        retrieval={
            **result["retrieval"],
            "insufficient": result["insufficient"],
            "insufficient_reason": result["insufficient_reason"],
            "followups": result["followups"],
            "supplements": result["supplements"],
        },
        model=result["model"],
        prompt_version=result["prompt_version"],
        latency_ms=result["latency_ms"],
        error=result["error"],
    )


def _record_ask_audit(
    db: Session, *, actor: User, session: QASession, question: str, result: dict[str, Any]
) -> None:
    """记录一次问答的审计（三源命中与失败原因全部如实落账）。"""
    record_audit(
        db,
        action=AuditAction.qa_ask,
        actor=actor,
        target_type="qa_session",
        target_id=session.id,
        reason=f"知识库问答：{question.strip()[:80]}",
        detail={
            "hit_count": result["retrieval"].get("hit_count"),
            "attachment_hit_count": result["retrieval"].get("attachment_hit_count"),
            "web_hit_count": result["retrieval"].get("web_hit_count"),
            "web_search_rounds": result["retrieval"].get("web_search_rounds"),
            "citations": len(result["citations"]),
            "insufficient": result["insufficient"],
            "latency_ms": result["latency_ms"],
            "model": result["model"],
            "error": result["error"],
        },
    )


def capabilities(db: Session, *, actor: User) -> dict[str, Any]:
    """问答能力自述（前端首屏展示，避免误以为检索是语义向量检索或已接入全网搜索）。"""
    settings = get_settings()
    from app.services.sources import get_adapter

    sources = qa_websearch.configured_sources()
    labels: list[str] = []
    for name in sources:
        try:
            labels.append(get_adapter(name).META.label)
        except Exception:  # noqa: BLE001 - 需授权/未知源不影响其余源的展示
            labels.append(name)

    return {
        "llm_configured": settings.llm_configured,
        # 真实会调用的模型（LLM_PROVIDERS 第一个），不是旧单模型配置 settings.LLM_MODEL
        "model": default_model_name(),
        "prompt_version": prompts.QA_PROMPT_VERSION,
        "retrieval_backend": settings.RETRIEVAL_BACKEND,
        "visible_chunk_total": _visible_chunk_count(db, actor),
        "default_top_k": DEFAULT_TOP_K,
        "max_top_k": MAX_TOP_K,
        "auto_title": True,
        "attachment_suffixes": qa_attachments.supported_suffixes(),
        "attachment_max_bytes": settings.QA_ATTACHMENT_MAX_BYTES,
        "web_search_sources": labels,
        "web_search_enabled": bool(sources),
        "note": (
            "回答依据三处证据：你可见的文献库片段、本轮上传的附件、以及（库内无据时自动触发的）"
            "联网官方学术检索结果；每条论断都给出可回溯的 [K编号] 引用。"
            "联网检索只调用 arXiv / Crossref / Semantic Scholar 等官方开放接口，不做网页抓取；"
            "当前检索为库内关键词检索（词面匹配 + 词频打分，含词项区分度过滤与加权候选窗口），非向量语义检索；"
            "会话标题由 AI 依据对话主题自动生成；未配置大模型时无法生成回答，系统会明确报错而不是编造内容"
        ),
    }
