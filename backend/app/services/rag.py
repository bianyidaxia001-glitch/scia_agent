"""片段级检索（FR2.3 全文检索基础 / FR2.5 引用片段来源）。

当前实现为 **keyword 后端**（子串匹配 + 词频打分），原因与边界必须说清楚：
- 它提供的是「全文检索 + 字段组合过滤 + 可定位片段」，**不是** FR2.3 要求的
  BM25 + 向量混合检索；混合检索需 OpenSearch + pgvector（Docker 环境，见 R28）。
- 打分是确定性的、可解释的（标题命中加权 + 词频 + 词项覆盖率），便于人工复核，
  也便于将来作为混合检索的基线对照。
- 检索质量依赖**候选窗口**的处理：常见学术词（laser / fusion 等）在库内命中面极广，
  若按任意顺序截断候选集，长尾相关文献连打分机会都没有（实库实测 Hit@8 会从 88% 掉到 0%）。
  因此这里先按词项区分度筛词、再按加权命中数排序取窗口，最后才做精确打分。

引用可溯源依赖本模块输出的 char_start/char_end（可精确定位回原文）。
"""

import logging
import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.models.user import User
from app.services import library
from app.services.metadata.dedup import tag_search_pattern

logger = logging.getLogger(__name__)

_LATIN_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9\-]{1,}")
MAX_QUERY_TERMS = 8
# 查询扩展词的独立配额：不与原查询词争抢 MAX_QUERY_TERMS。
# 实测问题（2026-11-07，83 篇英文语料）：中文提问「扫描速度对孔隙率有什么影响」扩展后
# 变成 "扫描速度… scan speed scanning porosity effect influence"，若与中文 bigram 混排后
# 统一截断到 8 个词，英文扩展词只剩前 6 个名额、中文 bigram 占掉后 2 个，而中文 bigram
# 在英文语料里命中数为 0 —— 原查询的语义信息完全丢失。故扩展词单独给配额。
MAX_EXPANSION_TERMS = 6


@dataclass(slots=True)
class ChunkHit:
    """命中的片段及其可溯源信息。"""

    chunk: DocumentChunk
    document: Document
    score: float
    matched_terms: list[str] = field(default_factory=list)
    snippet: str = ""
    snippet_start: int = 0

    @property
    def citation_key(self) -> str:
        """稳定的引用键（用于综述引用与前端定位）。"""
        return f"{self.document.id}#{self.chunk.chunk_index}"


def tokenize(text: str) -> list[str]:
    """朴素分词：英文单词 + 中文双字组合。

    中文按 bigram 切分是检索领域的常规折中（无需分词词典即可获得可用的召回），
    便于在无外部依赖的情况下先跑通可溯源的端到端链路。
    """
    terms: list[str] = [match.group(0).lower() for match in _LATIN_RE.finditer(text or "")]

    for run in re.findall(r"[\u4e00-\u9fff]+", text or ""):
        if len(run) == 1:
            terms.append(run)
            continue
        for index in range(len(run) - 1):
            terms.append(run[index : index + 2])

    # 去重并保持顺序，忽略过短词
    seen: set[str] = set()
    result: list[str] = []
    for term in terms:
        if len(term) < 2 or term in seen:
            continue
        seen.add(term)
        result.append(term)
    return result


def _snippet(text: str, terms: list[str], *, length: int, total_start: int) -> tuple[str, int]:
    """截取命中位置附近的片段，并给出片段在原文中的起始偏移。"""
    lowered = text.lower()
    position = -1
    for term in terms:
        found = lowered.find(term)
        if found >= 0 and (position < 0 or found < position):
            position = found
    position = max(position, 0)

    start = max(0, position - length // 3)
    end = min(len(text), start + length)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end]}{suffix}", total_start + start


def make_snippet(
    text: str, terms: list[str], *, length: int, total_start: int = 0
) -> tuple[str, int]:
    """公开的片段截取入口（文献分块与问答附件分块共用同一截取口径）。"""
    return _snippet(text, terms, length=length, total_start=total_start)


def score_chunk(*, text_lower: str, title_lower: str, terms: list[str]) -> tuple[list[str], float]:
    """片段打分：词频（封顶）+ 标题命中加权 + 词项覆盖率。

    文献库分块与问答附件分块共用同一口径，保证两类来源的得分可直接比较与合并排序。
    返回 (命中的词项, 得分)；无命中返回 ([], 0.0)。
    """
    matched: list[str] = []
    raw_score = 0.0
    for term in terms:
        occurrences = text_lower.count(term)
        in_title = term in title_lower
        if occurrences or in_title:
            matched.append(term)
            raw_score += min(occurrences, 5) + (2.0 if in_title else 0.0)

    if not matched:
        return [], 0.0

    coverage = len(matched) / len(terms)
    return matched, round(raw_score * (0.5 + coverage), 4)


def _corpus_stats(
    db: Session, *, base_conditions: list, terms: list[str]
) -> tuple[list[int], int]:
    """一次查询同时拿到「各词项命中数」与「可见片段总数」。

    为什么合并成一次：这两个值依赖**完全相同**的过滤条件、扫的是同一批分块。
    分成两次查等于把同一轮全表扫描做两遍——而 `LIKE '%term%'` 用不上索引，
    扫描代价是纯线性的，省一次就是实打实的减半。
    """
    if not terms:
        return [], 0
    row = db.execute(
        select(
            func.count(),
            *[
                func.sum(case((DocumentChunk.text_search.like(f"%{term}%"), 1), else_=0))
                for term in terms
            ],
        )
        .select_from(DocumentChunk)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(*base_conditions)
    ).first()
    if row is None:  # pragma: no cover - 聚合查询必然返回一行
        return [0] * len(terms), 0
    # 注意顺序：第 0 列是总数，其后才是各词项计数
    return [int(value or 0) for value in row[1:]], int(row[0] or 0)


def _select_prefilter_terms(
    terms: list[str], counts: list[int], *, total: int, ratio: float, min_corpus: int
) -> list[tuple[str, float]]:
    """按区分度挑选参与粗筛的词项，返回 [(词项, 加权系数)]。

    - 命中数为 0 的词项（库内根本没有）不参与粗筛：它们不可能带来候选，只会稀释加权；
      若全部为 0 则返回空列表（外层直接返回空结果，与原实现行为一致）；
    - **仅当可见片段数 ≥ min_corpus 时**才做区分度过滤：小范围检索（单篇文献综述等）里
      「命中占比」没有统计意义，过滤只会降低召回，此时全部词项参与粗筛；
    - 大库中片段命中占比 ≥ ratio 的词项视为**区分度过低**（如 laser / fusion 这类高频词）：
      丢弃它们能把候选集从数千行降到几十行，这是长尾相关文献进入打分窗口的关键；
    - 至少保留 1 个最低频词项：避免「查询词恰好都很常见」时直接返回空结果；
    - 加权系数取 1/(1+命中数)：越稀有的词项在候选排序里权重越高（IDF 式近似）。
    """
    if not terms or total <= 0:
        return []

    hits = [(term, count) for term, count in zip(terms, counts, strict=True) if count > 0]
    if not hits:
        return []

    if total < min_corpus:
        return [(term, 1.0 / (1.0 + count)) for term, count in hits]

    threshold = ratio * total
    ranked = sorted(hits, key=lambda pair: pair[1])
    kept = [pair for pair in ranked if pair[1] < threshold] or ranked[:1]
    return [(term, 1.0 / (1.0 + count)) for term, count in kept]


def search_chunks(
    db: Session,
    *,
    user: User,
    query: str,
    document_ids: list | None = None,
    tag: str | None = None,
    year: int | None = None,
    project_id: uuid.UUID | None = None,
    limit: int = 10,
    extra_terms: list[str] | None = None,
) -> list[ChunkHit]:
    """在可见范围内按关键词检索片段，返回按得分倒序的可引用结果。

    两段式实现（改这里前请先看模块说明里的第 3 条边界）：

    1. **候选粗筛**：统计各查询词项在可见范围内的片段命中数 → 丢弃区分度过低的常见词项 →
       按「区分度加权命中数」排序取前 N 段（N = `RETRIEVAL_CANDIDATE_LIMIT`）。
       历史实现是「任取前 limit×20 段」，在真实库（常见词命中 2000+ 段）里会让目标文献
       连打分机会都没有；改为加权排序后同一批查询的 Hit@8 从 0% 提升到 88%。
    2. **精确打分**：候选片段按「词频（封顶）+ 标题命中加权 + 词项覆盖率」打分后取 top-k。
       打分仍使用**全部**查询词项（含被粗筛丢弃的常见词），排序语义与历史版本一致。

    `extra_terms` 用于跨语言查询扩展：这些词（通常是英文）**单独享有**
    `MAX_EXPANSION_TERMS` 配额，不与 `query` 自身的词项争抢 `MAX_QUERY_TERMS`。
    调用方若已把扩展词拼进 `query`，应改用本参数，否则中英文混排截断会丢掉原查询语义。
    """
    settings = get_settings()
    terms = tokenize(query)[:MAX_QUERY_TERMS]
    # 扩展词先分词再并入，保证与 query 词项同构（同一套归一化规则），并去重
    if extra_terms:
        for extra in tokenize(" ".join(extra_terms))[:MAX_EXPANSION_TERMS]:
            if extra not in terms:
                terms.append(extra)
    if not terms:
        return []

    base_conditions = [library.visible_condition(user)]
    if document_ids:
        base_conditions.append(DocumentChunk.document_id.in_(document_ids))
    if tag:
        base_conditions.append(Document.tags_text.like(tag_search_pattern(tag)))
    if year is not None:
        base_conditions.append(Document.year == year)
    # 按研究方向过滤（2026-11-22）：候选粗筛与打分都只在该方向的文献里进行
    if project_id is not None:
        base_conditions.append(Document.project_id == project_id)

    counts, corpus_total = _corpus_stats(
        db, base_conditions=base_conditions, terms=terms
    )
    prefilter_terms = _select_prefilter_terms(
        terms,
        counts,
        total=corpus_total,
        ratio=settings.RETRIEVAL_COMMON_TERM_RATIO,
        min_corpus=settings.RETRIEVAL_COMMON_TERM_MIN_CORPUS,
    )
    if not prefilter_terms:
        return []

    weight_expr = None
    for term, weight in prefilter_terms:
        piece = case((DocumentChunk.text_search.like(f"%{term}%"), weight), else_=0.0)
        weight_expr = piece if weight_expr is None else weight_expr + piece

    candidate_limit = max(limit * 20, settings.RETRIEVAL_CANDIDATE_LIMIT)
    rows = db.execute(
        select(DocumentChunk, Document)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            *base_conditions,
            or_(*[DocumentChunk.text_search.like(f"%{term}%") for term, _weight in prefilter_terms]),
        )
        .order_by(weight_expr.desc())
        .limit(candidate_limit)
    ).all()

    hits: list[ChunkHit] = []
    for chunk, document in rows:
        matched, score = score_chunk(
            text_lower=chunk.text_search,
            title_lower=(document.title or "").lower(),
            terms=terms,
        )
        if not matched:
            continue

        snippet, snippet_start = _snippet(
            chunk.text, matched, length=settings.RETRIEVAL_SNIPPET_LENGTH, total_start=chunk.char_start
        )
        hits.append(
            ChunkHit(
                chunk=chunk,
                document=document,
                score=score,
                matched_terms=matched,
                snippet=snippet,
                snippet_start=snippet_start,
            )
        )

    hits.sort(key=lambda item: item.score, reverse=True)
    return hits[:limit]


def select_documents(
    db: Session,
    *,
    user: User,
    doc_ids: list | None = None,
    tag: str | None = None,
    year: int | None = None,
    limit: int = 30,
) -> list[Document]:
    """按可见范围与过滤条件选定文献集（综述与 Idea 生成共用，避免条件分叉导致越权）。

    - 显式传入 doc_ids 时逐个走可见性校验（不可见即 404，不静默丢弃）；
    - 否则按「本人可见 + 标签 + 年份」筛选，按入库时间倒序取前 limit 篇。
    """
    if doc_ids:
        documents: list[Document] = []
        for document_id in doc_ids:
            documents.append(library.get_visible(db, user, document_id))
        return documents[:limit]

    conditions = [library.visible_condition(user)]
    if tag:
        conditions.append(Document.tags_text.like(tag_search_pattern(tag)))
    if year is not None:
        conditions.append(Document.year == year)

    return list(
        db.scalars(
            select(Document)
            .where(*conditions)
            .order_by(Document.created_at.desc())
            .limit(limit)
        ).all()
    )


def ensure_chunks(db: Session, documents: list[Document]) -> int:
    """为缺少分块的文献补建分块，返回补建的总块数。"""
    from app.services import chunking

    created = 0
    for document in documents:
        if chunking.chunk_count(db, document.id) == 0:
            created += chunking.build_chunks(db, document)
    return created
