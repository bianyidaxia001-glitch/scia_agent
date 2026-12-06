"""AI 文献综述生成与**引用校验**（FR2.5）。

流程（每一步都可复核）：
1. 选文献集（可见范围内，可按标签/年份/显式 id 过滤）；
2. 无分块则自动建立分块（分块带 char_start/char_end，是可溯源的最小单位）；
3. 以主题为查询做**片段级检索**，取最相关的片段作为资料上下文；
   若检索无命中则回退为「按序取前 N 个片段」，并在记录中标注 `retrieval_mode=fallback`；
4. 调大模型（未配置则明确失败，绝不编造内容）；
5. **引用校验**：统计所有 [K编号] 标记并逐一核对是否对应真实片段；同时按章节做词面支撑度检查；
6. 落库并写审计（含可溯源率），供人工复核。

引用可溯源率的定义（写入验收矩阵）：
    可溯源率 = 能对应到真实资料片段的引用数 / 引用总数
另附章节级支撑度（引用片段的词面覆盖比例），用于识别「引用了片段但内容其实没被支撑」的情况。
"""

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import NoReturn

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.audit import AuditAction
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.models.review import Review, ReviewStatus
from app.models.user import User
from app.services import prompts, query_expansion, rag, review_extract, review_sections
from app.services.audit import record_audit
from app.services.citation_audit import audit_answer
from app.services.llm import LLMError, chat_json
from app.services.llm_providers import default_model_name

logger = logging.getLogger(__name__)


class JobCancelled(Exception):
    """任务被取消。**不是错误**，调用方应把它翻译成 cancelled 而不是 failed。

    单独一个异常类而不是让 generate_review 返回 None：返回 None 会让
    「正常返回但没结果」和「被取消」混在一起，调用方无法区分。
    """


#: 阶段名与小标题 —— 前端浮窗直接显示，别再自己拼一遍
STAGES: tuple[tuple[str, str], ...] = (
    ("select", "正在选文献"),
    ("chunk", "正在补齐分块"),
    ("retrieve", "正在检索片段"),
    ("extract", "正在抽取要点"),
    # 这一阶段内部按节循环，进度文案会换成「正在写第 3/5 节：主要方法路线」
    ("write", "正在分节撰写正文"),
    ("validate", "正在校验引用"),
)


def progress_total() -> int:
    """任务进度的总步数（B4-4）。

    = 固定阶段数（去掉 write 那一步）+ 节数。5 + 5 = 10。
    直接报 `len(STAGES)` 会让「写 5 节」在进度条上只走一格 ——
    而这一段恰恰是耗时最长的一步（实测 5 节 ≈ 40 秒）。
    """
    return len(STAGES) - 1 + len(review_sections.SECTION_PLAN)

CITATION_RE = re.compile(r"\[(K\d+)\]")
MAX_SUPPORT_TERMS = 200

#: 为「一篇都没检索到」的文献补块的条数上限。
#: 30 是「再多人也读不完」的界：一次综述最多 100 篇，全补会让 context 翻几倍，
#: 而超出的那些本来也是用户在表里看不完的行。
MAX_SUPPLEMENT_CHUNKS = 30


@dataclass(slots=True)
class SectionCheck:
    """单个章节的引用检查结果。"""

    heading: str
    citation_keys: list[str] = field(default_factory=list)
    valid_keys: list[str] = field(default_factory=list)
    support_ratio: float = 0.0
    traceable: bool = False
    unsupported_terms: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CitationReport:
    """整体引用校验报告。"""

    total: int = 0
    traceable: int = 0
    rate: float | None = None
    sections: list[SectionCheck] = field(default_factory=list)
    untraceable_sections: int = 0

    def as_dict(self) -> dict:
        return {
            "total_citations": self.total,
            "traceable_citations": self.traceable,
            "traceable_rate": self.rate,
            "untraceable_sections": self.untraceable_sections,
            "sections": [
                {
                    "heading": item.heading,
                    "citation_keys": item.citation_keys,
                    "valid_keys": item.valid_keys,
                    "support_ratio": item.support_ratio,
                    "traceable": item.traceable,
                    "unsupported_terms": item.unsupported_terms,
                }
                for item in self.sections
            ],
        }


def _collect_text(value: object) -> str:
    """把结构化内容拍平为文本，便于统一扫描引用标记。"""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return " ".join(_collect_text(item) for item in value)
    if isinstance(value, dict):
        return " ".join(_collect_text(item) for item in value.values())
    return ""


def validate_citations(content: dict, registry: dict[str, dict]) -> CitationReport:
    """校验综述内容的引用是否可溯源。"""
    settings = get_settings()
    report = CitationReport()

    flat = _collect_text(content)
    occurrences = CITATION_RE.findall(flat)
    report.total = len(occurrences)
    report.traceable = sum(1 for key in occurrences if key in registry)
    report.rate = round(report.traceable / report.total, 4) if report.total else None

    sections = content.get("sections")
    if not isinstance(sections, list):
        sections = []

    for raw_section in sections:
        if not isinstance(raw_section, dict):
            continue
        heading = str(raw_section.get("heading") or "未命名章节")
        body = str(raw_section.get("content") or "")
        declared = raw_section.get("citations")
        keys = CITATION_RE.findall(body)
        if isinstance(declared, list):
            keys.extend(str(item) for item in declared if str(item))

        check = SectionCheck(heading=heading, citation_keys=sorted(set(keys)))
        check.valid_keys = [key for key in check.citation_keys if key in registry]

        cited_text = " ".join(
            str(registry[key].get("snippet") or "") for key in check.valid_keys if key in registry
        )
        cited_lower = cited_text.lower()
        terms = rag.tokenize(CITATION_RE.sub(" ", body))[:MAX_SUPPORT_TERMS]

        if terms:
            covered = [term for term in terms if term in cited_lower]
            check.support_ratio = round(len(covered) / len(terms), 4)
            if check.support_ratio < settings.CITATION_SUPPORT_THRESHOLD:
                check.unsupported_terms = [
                    term for term in terms if term not in cited_lower
                ][:10]

        check.traceable = bool(check.valid_keys) and (
            check.support_ratio >= settings.CITATION_SUPPORT_THRESHOLD if terms else True
        )
        if not check.traceable:
            report.untraceable_sections += 1
        report.sections.append(check)

    return report


def select_documents(
    db: Session,
    *,
    actor: User,
    doc_ids: list | None,
    tag: str | None,
    year: int | None,
    max_documents: int,
    topic: str | None = None,
) -> list[Document]:
    """按可见范围选定综述所用的文献集（条件集中在 rag.select_documents）。

    传 `topic` 才按主题相关性选；预览类调用不传时保持「最近入库」的旧行为。
    """
    return rag.select_documents(
        db, user=actor, doc_ids=doc_ids, tag=tag, year=year, limit=max_documents, topic=topic
    )


def _supplement_uncovered(
    db: Session, *, documents: list[Document], hits: list[rag.ChunkHit]
) -> list[rag.ChunkHit]:
    """为「一篇片段都没命中」的文献各补一块，供抽取表使用。

    返回**新构造**的 hits（不改入参）。上限 `MAX_SUPPLEMENT_CHUNKS` 篇；
    补的是每篇 `chunk_index` 最小的那一块 —— 它通常是引言/方法开头，
    比随便挑一块更可能有「方法/样本」这类抽取维度需要的信息。
    """
    covered = {hit.document.id for hit in hits}
    missing = [document for document in documents if document.id not in covered]
    if not missing:
        return []

    settings = get_settings()
    document_map = {document.id: document for document in missing[:MAX_SUPPLEMENT_CHUNKS]}
    if not document_map:
        return []

    rows = db.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.document_id.in_(list(document_map)))
        .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
    ).all()

    # 每篇只留第一块
    first_chunks: dict = {}
    for chunk in rows:
        first_chunks.setdefault(chunk.document_id, chunk)

    result: list[rag.ChunkHit] = []
    for document_id, chunk in first_chunks.items():
        document = document_map.get(document_id)
        if document is None:
            continue
        result.append(
            rag.ChunkHit(
                chunk=chunk,
                document=document,
                score=0.0,
                matched_terms=[],
                snippet=chunk.text[: settings.RETRIEVAL_SNIPPET_LENGTH],
                snippet_start=chunk.char_start,
            )
        )
    return result


def _fail(
    db: Session,
    *,
    actor: User,
    review: Review,
    message: str,
    status_code: int,
    code: str,
    request: Request | None = None,
) -> NoReturn:
    """把一次失败的生成落账（含失败原因），便于排查，避免静默丢弃。"""
    review.status = ReviewStatus.failed.value
    review.error = message
    db.commit()
    record_audit(
        db,
        action=AuditAction.review_generate,
        result="failure",
        actor=actor,
        target_type="review",
        target_id=review.id,
        reason=message[:500],
        request=request,
    )
    raise ApiError(status_code, code, message)


def generate_review(
    db: Session,
    *,
    actor: User,
    topic: str,
    doc_ids: list | None = None,
    tag: str | None = None,
    year: int | None = None,
    max_documents: int | None = None,
    max_chunks: int | None = None,
    dimensions: list[str] | None = None,
    llm_client=None,
    request: Request | None = None,
    on_progress: Callable[[str, int, int], None] | None = None,
    on_created: Callable[[Review], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> Review:
    """生成文献综述（含引用校验）。

    ## 三个回调都是给「异步任务」用的（B2-6）

    - `on_progress(stage, current, total)`：每过一个阶段报一次进度。
      同步调用不传，行为与改造前完全一致。
    - `on_created(review)`：Review 行刚建出来就叫一次。异步任务据此早点拿到
      result_ref，取消时才能把「生成中」的空壳删掉 —— 否则用户取消后
      列表里会留一条永远不动的「生成中」。
    - `should_cancel()`：阶段之间的检查点。返回 True 时抛 `JobCancelled`。
      **只在阶段边界调，不在大模型调用内部** —— 那个调用同步且不可中断，
      在它中间检查没有意义，只会让取消晚一个阶段生效。

    同步路径三个都不传，函数逐行等价于改造前。
    """
    def _progress(stage: str, current: int, total: int) -> None:
        if on_progress is not None:
            on_progress(stage, current, total)

    def _checkpoint() -> None:
        if should_cancel is not None and should_cancel():
            raise JobCancelled("任务已被取消")

    settings = get_settings()
    started = time.perf_counter()
    total_steps = progress_total()
    max_documents = max_documents or settings.REVIEW_MAX_DOCUMENTS
    max_chunks = max_chunks or settings.REVIEW_MAX_CHUNKS

    # 传 topic：按主题相关性选文献。不传会拿最近入库的那批硬生成 ——
    # 实测「增材制造缺陷在线监测」在全是金融文献的最近批次里生成出
    # 「金融资源错配视角的增材制造…融资约束」这种两领域并列的综述。
    _progress(STAGES[0][1], 1, total_steps)
    _checkpoint()
    documents = select_documents(
        db,
        actor=actor,
        doc_ids=doc_ids,
        tag=tag,
        year=year,
        max_documents=max_documents,
        topic=topic,
    )
    if not documents:
        raise ApiError(422, "NO_DOCUMENTS", "没有可用于综述的文献，请先导入文献或调整过滤条件")

    # 1) 补齐分块
    #
    # 走 rag.ensure_chunks 而不是在这里自己抄一遍循环：两者是同一件事。
    # 抄一份的后果是「优化了公共函数、热路径却没受益」—— 综述恰恰是本项目最重的生成路径。
    # 批量版只发一条查询就能判定「谁缺块」，对已全部有块的常见情况几乎零成本。
    # **必须同步**：紧接着的 has_chunks 检查依赖分块已经落库。
    _progress(STAGES[1][1], 2, total_steps)
    _checkpoint()
    rag.ensure_chunks(db, documents)

    document_ids = [document.id for document in documents]
    has_chunks = (
        db.scalar(
            select(DocumentChunk.id).where(DocumentChunk.document_id.in_(document_ids)).limit(1)
        )
        is not None
    )
    if not has_chunks:
        raise ApiError(422, "NO_CHUNKS", "所选文献没有可用于综述的正文片段")

    review = Review(
        title=f"文献综述：{topic}"[:256],
        topic=topic[:512],
        status=ReviewStatus.generating.value,
        owner_id=actor.id,
        doc_ids=[str(item) for item in document_ids],
        document_count=len(documents),
        # 创建瞬间还不知道最终用哪个模型，先记「默认会用的」；
        # 调用成功后 write back 真实 model_name（见下方 `review.model = model_name`）。
        # 不用 settings.LLM_MODEL：那是旧单模型配置，配了 LLM_PROVIDERS 后会对不上，
        # 失败时快照里就会留下一个从没被调用过的模型名。
        model=default_model_name(),
        # 单字段放不下两套提示词，记成 `review-v2/review-section-v1`：
        # 既保留家族版本（历史对比用），也说明正文是哪一版产出的
        prompt_version=f"{prompts.PROMPT_VERSION}/{review_sections.section_prompt_version()}",
    )
    db.add(review)
    db.commit()
    db.refresh(review)

    # 拿到 Review 行就通知一次：异步任务据此能在取消时删掉这个空壳
    if on_created is not None:
        on_created(review)

    # 2) 以主题检索最相关片段（中文主题会自动做跨语言扩展：词表映射 / 大模型改写）
    _progress(STAGES[2][1], 3, total_steps)
    _checkpoint()
    hits, expansion = query_expansion.search_with_expansion(
        db,
        user=actor,
        query=topic,
        document_ids=document_ids,
        limit=max_chunks,
    )
    retrieval_mode = "relevance"
    if not hits:
        # 主题词在片段中未命中时退化为按序取片段，并如实记录（不假装检索命中）
        fallback_chunks = list(
            db.scalars(
                select(DocumentChunk)
                .where(DocumentChunk.document_id.in_(document_ids))
                .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
                .limit(max_chunks)
            ).all()
        )
        document_map = {document.id: document for document in documents}
        hits = [
            rag.ChunkHit(
                chunk=chunk,
                document=document_map[chunk.document_id],
                score=0.0,
                matched_terms=[],
                snippet=chunk.text[: settings.RETRIEVAL_SNIPPET_LENGTH],
                snippet_start=chunk.char_start,
            )
            for chunk in fallback_chunks
        ]
        retrieval_mode = "fallback_first_chunks"

    if not hits:
        _fail(
            db,
            actor=actor,
            review=review,
            message="所选文献没有任何分块内容，无法生成综述",
            status_code=422,
            code="NO_CHUNKS",
            request=request,
        )

    review.chunk_count = len(hits)
    db.commit()

    # 2.1) 给「一篇都没检索到」的文献补一块（B4-1）
    #
    # ## 为什么必须有这一步
    #
    # 检索只取 top-k 片段。实测 10 篇文献、max_chunks=12 时**只覆盖 5 篇**，
    # 另外 5 篇在抽取表里是整行空白 —— 用户选的是 10 篇，看到的对比是 5 篇，
    # 而界面上没有任何地方说「另外 5 篇没读到」。这是「表看起来很完整、
    # 实际少了一半」的静默错误，比报错更难发现。
    #
    # 补第一块（chunk_index 最小的那块）而不是「补摘要」：摘要常常只是题录，
    # 而正文第一块至少是真实内容。补进来的块 `score=0`、`matched_terms=[]`，
    # 在引用列表里能看出它不是检索命中的。
    supplemented = _supplement_uncovered(db, documents=documents, hits=hits)
    hits.extend(supplemented)
    if supplemented:
        logger.info("补充未覆盖文献的片段：%d 篇", len(supplemented))

    context, registry = prompts.build_context_blocks(hits)

    # 3) 先抽表，再写文（B4-1）
    #
    # 顺序有意义：抽取表是**主视图**，而它只依赖片段、不依赖正文。
    # 放在正文之后做，用户会先看到文章、再等一次模型 —— 主视图反而更晚出现。
    #
    # 失败不抛（见 review_extract 的模块注释）：表里记 status=unavailable，
    # 正文照常生成。用户至少还有一份能用的稿子，而不是整份失败。
    _progress(STAGES[3][1], 4, total_steps)
    _checkpoint()
    extraction = review_extract.extract_table(
        topic=topic,
        documents=documents,
        registry=registry,
        dimensions=dimensions,
        context=context,
        llm_client=llm_client,
    )

    # 4) 分节撰写正文（B4-4）
    #
    # 每节只吃「与它相关的那几行表格」+ 这些文献的片段，并回报用了哪几行。
    # 为什么不再一次写完：见 services/review_sections 的模块注释
    # （上下文被稀释、说不清某节依据哪几篇）。
    # `extract_table` 返回的就是表本身（status / dimensions / rows），不是包一层的
    # `{"extraction_table": ...}` —— 取错一层会静默拿到 None，五节全部「没有可用表格」，
    # 而正文照样生成，看着像「模型没用表格」（实测踩过）
    table = extraction if isinstance(extraction, dict) else None
    table = table if table is not None and table.get("status") == "ok" else None

    sections: list[dict] = []
    gaps: list[str] = []
    model_name = ""
    plan = review_sections.SECTION_PLAN
    for position, spec in enumerate(plan, start=1):
        # 进度文案带节名：浮窗上能看出「卡在发现与争议」而不是干等一根满格条
        _progress(
            f"正在写第 {position}/{len(plan)} 节：{spec.heading}",
            4 + position,
            total_steps,
        )
        # 检查点放在调用**之前**：调用本身不可中断，放在中间没有意义
        _checkpoint()
        rows: list[review_sections.SelectedRow] = []
        if table is not None:
            rows, _dims = review_sections.select_rows(table, spec)
        try:
            section = review_sections.write_section(
                spec=spec, topic=topic, rows=rows, registry=registry, llm_client=llm_client
            )
        except LLMError as exc:
            if exc.kind == "not_configured":
                _fail(
                    db,
                    actor=actor,
                    review=review,
                    message=str(exc),
                    status_code=422,
                    code="MODEL_NOT_CONFIGURED",
                    request=request,
                )
            _fail(
                db,
                actor=actor,
                review=review,
                message=f"模型调用失败（{spec.heading}）：{exc}",
                status_code=502,
                code="LLM_CALL_FAILED",
                request=request,
            )
        model_name = str(section.pop("model", "") or model_name)
        gaps.extend(section.pop("research_gaps", []))
        sections.append(section)

    # 表格不可用时（抽取失败）如实记进正文元数据：前端的「依据」会因此为空，
    # 不写这一句用户会以为是系统漏记了追溯信息
    table_available = table is not None
    content: dict = {
        "sections": sections,
        "timeline": [],
        "research_gaps": gaps[:8],
        "generation_mode": "per_section",
        "section_plan": [
            {"key": spec.key, "heading": spec.heading, "dimensions": list(spec.dimensions)}
            for spec in plan
        ],
        "table_available": table_available,
        "prompt_versions": {
            "review": prompts.PROMPT_VERSION,
            "section": review_sections.section_prompt_version(),
            "extract": (extraction or {}).get("prompt_version") if isinstance(extraction, dict) else None,
        },
    }

    # 5) 引用校验
    _progress(STAGES[5][1], total_steps, total_steps)
    # 两层是互补的，不是重复：
    #   validate_citations —— **章节级**：这一章有多少 key 有效、整章词项覆盖率。
    #     用来算可溯源率、填 review.citation_total 这些汇总字段。
    #   audit_answer       —— **论断级**：哪一句话没有引用、哪一句引错了。
    #     2026-12-03 加（R9）。只查 key 有效性会漏掉最典型的幻觉形态
    #     「说了一堆但一句没引」—— 那种句子没有 key 可查，key 级校验看不见。
    report = validate_citations(content, registry)

    # 把全文章节拼成一段交给论断级审计。
    # 保留标题：标题行长度短会被 orphan 豁免规则跳过，不会产生噪音。
    full_text = "\n".join(
        f"{str(item.get('heading') or '')}\n{str(item.get('content') or '')}"
        for item in (content.get("sections") or [])
        if isinstance(item, dict)
    )
    claim_audit = audit_answer(full_text, registry)

    content_payload = dict(content)
    content_payload["citations"] = [
        {"key": key, **registry[key]} for key in sorted(registry, key=lambda item: int(item[1:]))
    ]
    content_payload["citation_check"] = report.as_dict()
    content_payload["claim_audit"] = claim_audit.as_dict()
    content_payload["extraction_table"] = extraction
    content_payload["retrieval_mode"] = retrieval_mode
    content_payload["context_keys"] = sorted(registry.keys(), key=lambda item: int(item[1:]))
    if expansion is not None:
        # 如实记录主题检索是否用了跨语言/同义扩展
        content_payload["query_expansion"] = expansion.as_dict()

    review.content = content_payload
    review.model = model_name
    review.citation_total = report.total
    review.citation_traceable = report.traceable
    review.traceable_rate = report.rate
    review.generation_ms = int((time.perf_counter() - started) * 1000)
    review.status = ReviewStatus.completed.value
    review.error = None
    db.commit()
    db.refresh(review)

    record_audit(
        db,
        action=AuditAction.review_generate,
        result="success",
        actor=actor,
        target_type="review",
        target_id=review.id,
        detail={
            "topic": topic,
            "documents": review.document_count,
            "chunks": review.chunk_count,
            "model": model_name,
            "prompt_version": prompts.PROMPT_VERSION,
            "retrieval_mode": retrieval_mode,
            "extraction_status": extraction.get("status"),
            "extraction_rows": extraction.get("summary", {}).get("documents", 0),
            "extraction_unsourced_cells": extraction.get("summary", {}).get("unsourced", 0),
            "citation_total": report.total,
            "citation_traceable": report.traceable,
            "traceable_rate": report.rate,
            "generation_ms": review.generation_ms,
        },
        request=request,
    )
    return review


def delete_review(db: Session, review: Review) -> None:
    """删除综述（引用与校验结果一并删除，历史可通过审计追溯）。"""
    db.delete(review)
    db.commit()
