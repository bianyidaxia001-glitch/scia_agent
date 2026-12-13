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
import time
import uuid
from dataclasses import dataclass, field

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.models.user import User
from app.services import library, scope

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
    max_per_document: int | None = None,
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

    ## `max_per_document`：给「人看」还是给「模型看」

    **一个人搜索时想看的是「哪几篇文献相关」，不是「同一篇文献的 10 段话」。**
    实测（M4，2026-12-13）：中文提问时，那唯一一篇中文文献《金融市场一体化对
    企业合规发展的影响研究》会把前 3 名全占掉 —— 用户看到的是同一条重复 3 次，
    能挑的文献只有 1 篇，而库里其实有 337 篇。

    所以：
    - **给人看的列表**（`/rag/search`、评测）传 `2`：每篇最多 2 段，前 5 条能覆盖 3–5 篇
    - **给模型看的上下文**（QA / 综述）**不传**（None）：模型需要同一篇的多个段落才读得懂
      前因后果，去重会让它只看到碎片

    默认 None = 不去重，保持历史行为 —— 这类「改变所有调用方语义」的默认值不能翻转。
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

    # 可见性 / 标签 / 年份 / 课题走公共函数（B3-27）。
    # `document_ids` 留在本地：这里按 `DocumentChunk.document_id` 过滤，
    # 而 qa 那边按 `Document.id` —— 字段不同，强行统一会给其中一方加无谓的 join 依赖。
    base_conditions = scope.scope_conditions(
        user, tag=tag, year=year, project_id=project_id
    )
    if document_ids:
        base_conditions.append(DocumentChunk.document_id.in_(document_ids))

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
    if max_per_document is None:
        return hits[:limit]

    # 按文献去重：保留每篇得分最高的前 `max_per_document` 段，顺序仍按得分。
    # **在截断之前做**：先 `hits[:limit]` 再去重的话，若前 10 段全来自同一篇，
    # 去重后只剩 1 条 —— 用户以为库里有 1 篇相关文献，实际有很多。
    per_doc: dict[uuid.UUID, int] = {}
    kept: list[ChunkHit] = []
    for hit in hits:
        doc_id = hit.document.id
        used = per_doc.get(doc_id, 0)
        if used >= max_per_document:
            continue
        per_doc[doc_id] = used + 1
        kept.append(hit)
        if len(kept) >= limit:
            break
    return kept


def select_documents(
    db: Session,
    *,
    user: User,
    doc_ids: list | None = None,
    tag: str | None = None,
    year: int | None = None,
    limit: int = 30,
    topic: str | None = None,
) -> list[Document]:
    """按可见范围与过滤条件选定文献集（综述与 Idea 生成共用，避免条件分叉导致越权）。

    - 显式传入 `doc_ids` 时逐个走可见性校验（不可见即 404，不静默丢弃）；
    - 给了 `topic` 时**按主题相关性选**：先跨库检索该主题的片段，
      再按得分顺序取这些片段所属的文献（见 `_select_documents_by_topic`）；
    - 都没给时按入库时间倒序取前 limit 篇。

    ## 为什么要有 topic 这条路（2026-12-02）

    原来只有「入库时间倒序」。生成 IDR / 综述时先用它取前 N 篇，再在这 N 篇里检索 ——
    等于**先按时间圈一个范围，再指望主题恰好落在里面**。

    实测后果（真实的 confusion，不是理论风险）：
    演示库里最近入库的 8 篇全是金融文献，用户输入「增材制造缺陷在线监测」生成 IDR，
    拿到的是「基于金融资源错配视角的增材制造缺陷监测设备融资约束研究」——
    标题里两个领域并列，可行性段落还写着「数据来源于 CSMAR、Wind 等金融数据库」。

    检索本身没问题（同一主题跨全库检索，top 命中全是增材制造论文，29.71 分）。
    问题出在检索被限制在那 8 篇金融文献里。

    所以顺序反过来了：**主题检索在前，文献选择在后**。
    """
    if doc_ids:
        documents: list[Document] = []
        for document_id in doc_ids:
            documents.append(library.get_visible(db, user, document_id))
        return documents[:limit]

    if topic is not None and topic.strip() != "":
        return _select_documents_by_topic(
            db, user=user, topic=topic.strip(), tag=tag, year=year, limit=limit
        )

    conditions = scope.scope_conditions(user, tag=tag, year=year)

    return list(
        db.scalars(
            select(Document)
            .where(*conditions)
            .order_by(Document.created_at.desc())
            .limit(limit)
        ).all()
    )


def _select_documents_by_topic(
    db: Session,
    *,
    user: User,
    topic: str,
    tag: str | None,
    year: int | None,
    limit: int,
) -> list[Document]:
    """按主题相关性选文献：检索片段 → 按得分取所在文献。

    ## 为什么用 search_with_expansion 而不是 search_chunks

    中文主题常要跨语言才命中：本库材料方向的文献多为英文，
    「增材制造缺陷在线监测」直接检索是 0 条，扩展出
    `additive manufacturing / online monitoring / defect` 之后 top 命中 29.71 分。
    只调 `search_chunks` 会让中文主题在这类语料上直接判「无文献」——
    那是假阴性，比选错更糟。

    ## 为什么取 limit × 4 个片段

    一篇文献可能贡献多段，片段数等于文献数时会选不满。
    ×4 在实测里能稳定凑齐（198 篇库，主题检索 top30 覆盖 12+ 篇不同文献），
    又不会让查询重到影响生成延迟。

    ## 没有命中时返回空列表

    调用方据此抛 `NO_DOCUMENTS`，用户看到的是「没有与该方向相关的文献」——
    比拿不相关文献硬生成一段看似合理的胡说更诚实。

    ## 为什么先 ensure_chunks 再检索

    检索只能看到已有分块。原流程是「先按时间选文献 → 再建分块 → 再检索」，
    顺序反过来之后，**新导入、还没建分块的文献会被主题检索完全漏掉** ——
    表现成「刚导入十篇材料论文，生成 IDR 却说没有相关文献」。
    这个坑是写回归测试时踩出来的（测试文献没有分块，检索 0 命中）。
    """
    # 局部 import：query_expansion 反过来依赖 rag，模块级 import 会成环
    from app.services import query_expansion

    # 候选集：与最终返回同一套可见性 / 标签 / 年份条件，但不限数量 ——
    # 先有全量候选才能保证「没被时间顺序挡掉的好文献」也有资格被检索到
    # （这条不是风格问题：方案表 D0 实测，任何上限都会让 Hit@8 从 88% 掉到 0%）
    conditions = scope.scope_conditions(user, tag=tag, year=year)
    candidates = list(db.scalars(select(Document).where(*conditions)).all())
    if not candidates:
        return []
    # 补齐分块，否则新导入的文献在检索里等于不存在
    ensure_chunks(db, candidates)

    hits, _expansion = query_expansion.search_with_expansion(
        db,
        user=user,
        query=topic,
        tag=tag,
        year=year,
        limit=limit * 4,
        # 不调模型改写：生成 IDR/综述本身就要调一次模型，
        # 选文献这一步再调一次会让首字延迟翻倍，且改写的收益由领域词表已覆盖
        allow_llm=False,
    )

    ordered_ids: list = []
    seen: set = set()
    for hit in hits:
        document_id = hit.chunk.document_id
        if document_id in seen:
            continue
        seen.add(document_id)
        ordered_ids.append(document_id)
        if len(ordered_ids) >= limit:
            break

    if not ordered_ids:
        return []

    rows = db.scalars(select(Document).where(Document.id.in_(ordered_ids))).all()
    by_id = {row.id: row for row in rows}
    # 保持检索得分顺序，不是数据库返回顺序
    return [by_id[document_id] for document_id in ordered_ids if document_id in by_id]



def ensure_chunks(db: Session, documents: list[Document]) -> int:
    """为缺少分块的文献补建分块，返回补建的总块数。

    ## 为什么先批量问一次「谁有块」，而不是逐篇 chunk_count

    旧实现逐篇调 `chunk_count`，每篇一次查询。而调用方给的不是「最终要用的 40 篇」：
    `_select_documents_by_topic` 传的是**全量可见文献**（先有全量候选才能让长尾相关文献
    有资格参与检索，见该函数注释）。于是每次生成综述/选题都白付 N 次查询，
    N = 可见文献数。演示库 86 篇无感；真实库 3000 篇就是 3000 次往返，且随文献量线性增长。

    改成先用 `SELECT DISTINCT document_id WHERE document_id IN (...)` 问清「谁已经有块」，
    之后只对真正缺块的调 `build_chunks`。id 数量大时分批，理由见下。

    ## 语义没有变（四条硬约束，别改）

    1. **幂等**：已经有块的文献不会重建 —— `build_chunks` 是「先删再建」语义，
       重建会白删一遍并在并发/嵌套事务下删掉别人的索引（见 `experiment_compare._load_chunks`）。
    2. **同步**：建完才返回。`review.generate_review` 紧接着就查 `has_chunks`，
       改成异步/延迟会让它查到自己还没建完的库，误判「没有正文片段」。
    3. **不吞异常**：单篇 `build_chunks` 抛错会中断整个循环。需要隔离的调用方
       （`experiment_compare`）自己保留了 try/except，**不要**为了统一而把这个语义改掉。
    4. **传进来的列表应当已去重**：同一篇出现两次会对它 `build_chunks` 两次
       （第二次先删再建，结果正确但白跑一遍）。当前调用方都是去重后的集合，这里不做去重
       是为了不掩盖调用方的问题 —— 但新增调用方时请注意。

    ## 为什么 `in_` 要分批

    `in_(doc_ids)` 会把每个 id 展开成一个绑定参数，而这里的 N 是**库大小**（见上）。
    绑定参数上限：SQLite 3.32+ 是 32766，**3.32 之前是 999**；PostgreSQL 是 65535。
    演示库与测试库都远不到，但旧发行版自带的 SQLite（3.31）在千篇级文献上会直接
    `too many SQL variables` —— 而这是**旧实现没有的故障模式**（逐篇只有 1 个参数）。
    按 500 分批后，3000 篇只是 6 条查询，量级上与「N 次」仍然差三个数量级。
    """
    from app.services import chunking

    if not documents:
        return 0

    started = time.monotonic()
    doc_ids = [document.id for document in documents]

    # 分批查「谁已经有块」。500 < SQLite 旧版 999 的上限，留一半余量给同语句里的其它参数。
    _BATCH = 500
    have: set = set()  # 已有分块的 document_id
    for start in range(0, len(doc_ids), _BATCH):
        have.update(
            db.scalars(
                select(DocumentChunk.document_id)
                .where(DocumentChunk.document_id.in_(doc_ids[start : start + _BATCH]))
                .distinct()
            ).all()
        )
    pending = [document for document in documents if document.id not in have]

    created = 0
    for document in pending:
        created += chunking.build_chunks(db, document)

    # 「全都已有分块」是最常见的情况（每次生成都会命中），打 info 会把日志刷满
    logger.log(
        logging.INFO if created else logging.DEBUG,
        "补建分块：待检 %s 篇 / 实建 %s 篇 → %s 块，耗时 %.1fs（分块已落库，后续不再重复）",
        len(documents),
        len(pending),
        created,
        time.monotonic() - started,
    )
    return created
