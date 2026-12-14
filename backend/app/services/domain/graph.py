"""FR5.3 材料—工艺—参数—缺陷—性能知识图谱：构建、查询与推理。

设计要点：
- **派生数据、可重建**：图谱完全由文献抽取结果派生，构建时整体重建（delete + rebuild），
  因此实体/关系计数天然一致，不会因重复构建而虚增（不是「攒数字」，而是可复现的派生结果）；
- **实体类型**：材料 / 工艺 / 参数 / **参数取值** / 缺陷 / 性能 / **性能取值**（属性—值图，便于按目标性能检索）；
- **关系带证据**：每条关系保存支持次数与最多 3 条证据（文献、分块、字符区间、片段），可回溯；
- **极性**：参数→缺陷/性能的边带极性（+1 提升/加剧，−1 降低/抑制），依据所在小句的影响词表判定；
- **查询**：按类型/关键词检索、邻居查询、路径查询（BFS ≤3 跳）、材料画像与参数影响聚合（推理式连接）。
"""

from __future__ import annotations

import logging
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.audit import AuditAction
from app.models.document import Document
from app.models.domain import (
    SOURCE_LEXICON,
    SOURCE_MERGED,
    EntityType,
    GraphBuild,
    GraphEntity,
    GraphMergeMapping,
    GraphRelation,
    RelationPredicate,
)
from app.models.user import User
from app.services.audit import record_audit
from app.services.domain import analysis as analysis_service
from app.services.domain import finance_ontology
from app.services.domain import ontology
from app.services.domain import ontology_adapters
from app.services.domain.extraction import split_sentences

logger = logging.getLogger(__name__)

MAX_EVIDENCE = 3
MAX_PATH_HOPS = 3
_SNIPPET = 200
_VALUE_EPS = 1e-9


def _normalize(name: str) -> str:
    """实体规范名归一化（小写、去空白），用于唯一索引与检索。"""
    return " ".join(name.strip().lower().split())


def _value_text(
    *, unit: str, value_min: float | None, value_max: float | None, text_value: str | None
) -> str | None:
    """参数/性能的**取值本身**（区间用「—」连接）；没有取值返回 None。

    2026-11-22（S3）：原来这里返回 `f"{canonical} {取值}"`，调用方又拼成
    `name=f"{canonical}={返回值}"`，于是库里长出一批
    「扫描速度=扫描速度 1000mm/s」——同一个参数名出现两遍。
    取值和参数名分开由调用方组合，展示用的「参数 取值」也由调用方拼
    （`display=f"{canonical} {取值}"`），这样 name 和 display 各只有一份参数名。
    """
    if text_value:
        return text_value
    if value_min is None:
        return None
    if value_max is not None and abs(value_max - value_min) > _VALUE_EPS:
        body = f"{_fmt(value_min)}—{_fmt(value_max)}"
    else:
        body = _fmt(value_min)
    return f"{body}{unit}".strip()


def _fmt(value: float) -> str:
    """数值展示：整数不带小数点。"""
    return str(int(value)) if abs(value - round(value)) < _VALUE_EPS else f"{value:g}"


@dataclass(slots=True)
class _RelationAccumulator:
    """构建期关系累积器（合并同一三元组的多条证据与极性）。"""

    polarity_sum: int = 0
    count: int = 0
    confidence: float = 0.0
    evidence: list[dict[str, Any]] = field(default_factory=list)
    #: 抽取来源（B9-6）。`relate()` 时按需升级成 `merged`。
    source: str = "lexicon"


class _GraphBuilder:
    """构建期缓存（实体索引 + 关系累积），避免逐条查询数据库。"""

    def __init__(self) -> None:
        self.entities: dict[tuple[str, str], GraphEntity] = {}
        self.documents: dict[tuple[str, str], set[uuid.UUID]] = defaultdict(set)
        self.relations: dict[tuple[uuid.UUID, str, uuid.UUID], _RelationAccumulator] = {}
        self.created = 0
        #: 本次构建的本体使用计数（B9-8）：`{"additive": 91, "generic": 1}`
        self.ontology_counts: dict[str, int] = defaultdict(int)

    def note_ontology(self, ontology_id: str) -> None:
        """记一次「这笔文献用了哪个本体」——B9-8 的报告要按本体统计。

        在分流处调用一次即可。放在 builder 上而不是返回值里，是因为
        `build_graph` 的分支路径多（lexicon / llm），逐个返回容易漏。
        """
        self.ontology_counts[ontology_id] += 1

    def source_counts(self) -> dict[str, int]:
        """当前实体的来源分布（B9-8）。

        从**已落库的实体对象**统计而不是增量计数：同一实体可能先由词典建、
        后被模型命中（来源升级成 `merged`），增量计数会把它记两次。
        构建结束前所有实体都在 `self.entities` 里，遍历一次最准。
        """
        counts: dict[str, int] = defaultdict(int)
        for entity in self.entities.values():
            counts[entity.source] += 1
        return dict(counts)

    def entity(
        self,
        db: Session,
        *,
        entity_type: str,
        name: str,
        display: str | None = None,
        attributes: dict[str, Any] | None = None,
        document_id: uuid.UUID | None = None,
        source: str = "lexicon",
    ) -> GraphEntity:
        """取或建一个实体节点。

        `source`（B9-6）：`lexicon` / `llm` / `manual`。同一实体被不同来源的
        路径都抽到时标 `merged` —— 用户需要知道这个节点是「词典确定的」还是
        「模型抽的」，两者可信度不同。
        """
        key = (entity_type, _normalize(name))
        existing = self.entities.get(key)
        if existing is not None:
            existing.mention_count += 1
            if document_id is not None:
                self.documents[key].add(document_id)
                existing.document_count = len(self.documents[key])
            # 来源合并：先到的是 lexicon、后到的是 llm（或反过来）→ merged
            if existing.source != source and existing.source != SOURCE_MERGED:
                existing.source = SOURCE_MERGED
            return existing

        entity = GraphEntity(
            entity_type=entity_type,
            canonical_name=name,
            normalized_name=_normalize(name),
            display_name=display or name,
            attributes=attributes or {},
            mention_count=1,
            document_count=1 if document_id is not None else 0,
            source=source,
        )
        db.add(entity)
        db.flush()
        self.entities[key] = entity
        if document_id is not None:
            self.documents[key].add(document_id)
        self.created += 1
        return entity

    def relate(
        self,
        subject: GraphEntity,
        predicate: str,
        obj: GraphEntity,
        *,
        polarity: int = 0,
        confidence: float = 0.0,
        evidence: dict[str, Any] | None = None,
        source: str = "lexicon",
    ) -> None:
        key = (subject.id, predicate, obj.id)
        accumulator = self.relations.get(key)
        if accumulator is None:
            accumulator = _RelationAccumulator()
            accumulator.source = source
            self.relations[key] = accumulator
        elif accumulator.source != source and accumulator.source != SOURCE_MERGED:
            # 同一条边被两种来源都抽到 → merged
            accumulator.source = SOURCE_MERGED
        accumulator.count += 1
        accumulator.polarity_sum += polarity
        accumulator.confidence = max(accumulator.confidence, confidence)
        if evidence is not None and len(accumulator.evidence) < MAX_EVIDENCE:
            # 同一句在同一三元组里可能被多次触发，证据去重让列表更有信息量
            fingerprint = (evidence.get("chunk_id"), evidence.get("char_start"), evidence.get("char_end"))
            existing = {
                (item.get("chunk_id"), item.get("char_start"), item.get("char_end"))
                for item in accumulator.evidence
            }
            if fingerprint not in existing:
                accumulator.evidence.append(evidence)

    def flush_relations(self, db: Session) -> tuple[int, int]:
        created = 0
        for (subject_id, predicate, object_id), accumulator in self.relations.items():
            polarity = 0
            if accumulator.polarity_sum > 0:
                polarity = 1
            elif accumulator.polarity_sum < 0:
                polarity = -1
            db.add(
                GraphRelation(
                    subject_id=subject_id,
                    object_id=object_id,
                    predicate=predicate,
                    polarity=polarity,
                    confidence=round(accumulator.confidence, 4),
                    support_count=accumulator.count,
                    evidence=list(accumulator.evidence),
                    source=accumulator.source,
                )
            )
            created += 1
        db.flush()
        return created, 0


def _evidence_item(
    *, document: Document, chunk_id: uuid.UUID | None, char_start: int, char_end: int, text: str
) -> dict[str, Any]:
    """构造一条可回溯的证据（文献 + 分块 + 字符区间 + 片段）。"""
    return {
        "document_id": str(document.id),
        "document_title": document.title,
        "chunk_id": str(chunk_id) if chunk_id else None,
        "char_start": char_start,
        "char_end": char_end,
        "snippet": text[: _SNIPPET],
    }


def _polarity_for(sentence: str, *, suppressed: bool) -> int:
    """依据影响词表判定参数对缺陷/性能的作用极性。"""
    if suppressed:
        return -1
    score = 0
    for cue in ontology.INCREASE_CUES:
        if cue in sentence:
            score += 1
    for cue in ontology.DECREASE_CUES:
        if cue in sentence:
            score -= 1
    if score > 0:
        return 1
    if score < 0:
        return -1
    return 0


def _predicate_for(polarity: int, *, target_is_defect: bool) -> str:
    """极性 → 谓词（对缺陷用 mitigates 表示抑制，其余用 influences）。"""
    if target_is_defect and polarity < 0:
        return RelationPredicate.mitigates.value
    return RelationPredicate.influences.value


def _sentence_buckets(items: list[tuple[int, Any]], sentence_spans: list[tuple[int, int, str]]) -> dict[int, list[Any]]:
    """把带位置的对象按所属句子归桶（句子索引 → 对象列表）。"""
    buckets: dict[int, list[Any]] = defaultdict(list)
    for position, item in items:
        for index, (start, end, _text) in enumerate(sentence_spans):
            if start <= position < end:
                buckets[index].append(item)
                break
    return buckets


# ---------------------------------------------------------------- 金融本体分支
#
# 2026-11-15 新增。原 build_graph 只认材料本体（工艺参数/缺陷/材料/性能/工艺），
# 实测 5 篇金融文献抽出 **0 个实体**——「激光功率」「球化」「孔隙」在金融文本里不存在。
# 而演示语料已切成金融为主（106/197 篇），切到金融方向时图谱页会是空的。
#
# 分流原则：**材料路径一行不改**（需求方已认可其效果），金融文献走 finance_ontology。

#: 单句可接受实体上限。超了就跳过该句 —— 长句里实体两两相连会产生 n² 条无依据的边，
#: 图谱会变成毛球，比空图更糟。
_FINANCE_MAX_ENTITIES_PER_SENTENCE = 8

#: 关系规则：(源类型, 谓词, 目标类型)。
#: 只连语义明确的方向，不做任意两两共现 —— 「企业」和「银行」同句不必然有关系。
_FINANCE_RELATION_RULES: tuple[tuple[str, str, str], ...] = (
    (finance_ontology.ENTITY_POLICY, finance_ontology.PRED_AFFECTS, finance_ontology.ENTITY_OUTCOME),
    (finance_ontology.ENTITY_MARKET, finance_ontology.PRED_AFFECTS, finance_ontology.ENTITY_OUTCOME),
    (finance_ontology.ENTITY_POLICY, finance_ontology.PRED_THROUGH, finance_ontology.ENTITY_MECHANISM),
    (finance_ontology.ENTITY_POLICY, finance_ontology.PRED_APPLIES_TO, finance_ontology.ENTITY_SUBJECT),
    (finance_ontology.ENTITY_THEORY, finance_ontology.PRED_EXPLAINS, finance_ontology.ENTITY_MECHANISM),
    (finance_ontology.ENTITY_POLICY, finance_ontology.PRED_EVALUATED_BY, finance_ontology.ENTITY_METHOD),
    (finance_ontology.ENTITY_SUBJECT, finance_ontology.PRED_IN_MARKET, finance_ontology.ENTITY_MARKET),
    # 机制 → 结果：金融实证论文的标准写法是「政策 →（通过）机制 → 结果」。
    # 少了这一条，中介链条会断在中间，图上只能看到「政策→机制」和「政策→结果」
    # 两截，看不出机制到底影响什么。
    (finance_ontology.ENTITY_MECHANISM, finance_ontology.PRED_AFFECTS, finance_ontology.ENTITY_OUTCOME),
)


def _is_finance_document(document: Document) -> bool:
    """是否走金融本体。

    判据只用学科标签，不用关键词猜 —— 文献入库时已按学科打标
    （`tag_material_subject.py` / `seed_finance_literature.py`），标签是唯一可信依据。
    """
    return "金融经济" in (document.tags_text or "")


def _finance_hits(text: str) -> dict[str, list[tuple[int, int, str, finance_ontology.FinanceTerm]]]:
    """在文本中抽取各类型的金融实体（含位置，供同句判定与证据锚点使用）。"""
    hits: dict[str, list[tuple[int, int, str, finance_ontology.FinanceTerm]]] = {}
    for entity_type, (index, pattern) in finance_ontology.FINANCE_PATTERNS.items():
        found: list[tuple[int, int, str, finance_ontology.FinanceTerm]] = []
        for match in pattern.finditer(text):
            spec = index.get(match.group(1).strip().lower())
            if spec is None:  # pragma: no cover - 索引与正则同源，理论上不会缺
                continue
            found.append((match.start(), match.end(), match.group(1), spec))
        if found:
            hits[entity_type] = found
    return hits


def _build_finance_document(db: Session, builder: "_GraphBuilder", document: Document) -> None:
    """把一篇金融文献的实体与关系喂进构建器。

    以**句**为单位：同句共现才算有关系，跨句不连。
    这是刻意的保守选择 —— 摘要里「政策在 A 句、结果在 B 句」的情况很常见，
    但那种关联靠共现根本判不出方向，连上去就是假关系。
    """
    for chunk in analysis_service.document_chunks(db, document):
        text = chunk.text or ""
        if not text.strip():
            continue
        base = chunk.char_start
        for sentence_start, sentence_end, sentence_text in split_sentences(text):
            hits = _finance_hits(sentence_text)
            total = sum(len(items) for items in hits.values())
            if total == 0 or total > _FINANCE_MAX_ENTITIES_PER_SENTENCE:
                continue

            # 同句同一实体只建一次，避免同句重复提及被算成多条边
            entities: dict[str, list[GraphEntity]] = {}
            for entity_type, items in hits.items():
                seen: set[str] = set()
                bucket: list[GraphEntity] = []
                for _start, _end, surface, spec in items:
                    if spec.canonical in seen:
                        continue
                    seen.add(spec.canonical)
                    bucket.append(
                        builder.entity(
                            db,
                            entity_type=entity_type,
                            name=spec.canonical,
                            attributes={
                                "category": spec.category,
                                "ontology": "finance",
                                "surface": surface,
                            },
                            document_id=document.id,
                        )
                    )
                entities[entity_type] = bucket

            evidence = _evidence_item(
                document=document,
                chunk_id=chunk.id,
                char_start=base + sentence_start,
                char_end=base + sentence_end,
                text=sentence_text,
            )
            for source_type, predicate, target_type in _FINANCE_RELATION_RULES:
                for source in entities.get(source_type, ()):
                    for target in entities.get(target_type, ()):
                        if source is target:
                            continue
                        builder.relate(
                            source,
                            predicate,
                            target,
                            confidence=0.65,
                            evidence=evidence,
                        )


def _locate_in_chunk(quote: str, text: str) -> tuple[int, int] | None:
    """在 chunk 原文里定位 quote 的字符区间。

    `llm_extraction.parse_extraction` 已经校验过 quote 确实在文本里，
    但那是「压缩空格后」的比对，位置会偏。这里做三次尝试：
    精确 → 压缩空格后（按词回溯）→ 放弃（返回 None，字符区间记为 0）。

    返回 None 时不丢关系，只是证据区间退化成整段 —— 有 snippet 仍可回溯。
    """
    if not quote:
        return None
    pos = text.find(quote)
    if pos >= 0:
        return pos, pos + len(quote)

    # 压缩空格后仍要能对上：模型常把「3847 个」写成「3847个」
    tight_quote = "".join(quote.split())
    tight_text = "".join(text.split())
    pos = tight_text.find(tight_quote)
    if pos < 0:
        return None
    # tight 下标回不到原文下标（中间夹着空白），所以只给个粗区间：
    # 从 0 开始取 quote 长度那么多字符，足够让前端截到相邻片段
    return max(0, pos), min(len(text), pos + len(quote))


def _build_llm_document(
    db: Session, builder: "_GraphBuilder", document: Document, spec: Any
) -> None:
    """用 LLM 通用抽取建一篇文献的图（B9-5 + B9-6 缓存）。

    ## 为什么按 chunk 调而不是整篇一次

    整篇一次：提示词太长（3000+ 字），模型会漏掉后半部分，而且退一步重试的粒度太粗。
    按 chunk：单 chunk 失败只丢那一段，其余照常。

    ## 「不重抽」怎么实现（B9-6）

    `build_graph` 是整体重建 —— 进来就删光未锁定的实体与关系。所以
    「这篇抽过了就跳过」会让它从图上消失。正确做法是**重放上次的结果**：

        1. 查 `domain_extractions` 有没有 (本文献, 本本体) 且版本相符的缓存
        2. 有 → 直接用，**一次模型都不调**
        3. 没有 → 调模型，抽完把结果**存进缓存**，下次就算重建也不再问

    版本串由 `llm_extraction.ontology_version()` 给（提示词版本 + 代码版本）。
    改了提示词或改了清洗规则，缓存自动失效。

    ## 为什么缓存要按「整篇」而不是「按 chunk」

    chunk 由 `chunking.build_chunks` 决定，文本改了 chunk 就变，按 chunk 缓存
    会出现「一半命中一半不命中」的混合状态 —— 那正是结果不一致的来源。
    整篇一份快照，要么全用、要么全重抽，没有中间态。

    ## 失败处理

    单个 chunk 失败 → 记 warning 并继续。**失败的 chunk 也写进缓存**
    （实体/关系为空）——否则下次建图会重试它，又产生一次不确定的结果。
    整篇一个 chunk 都没成功 → 记 warning，该文献在图上没有节点。
    """
    from app.services.domain import extraction_cache, llm_extraction

    version = llm_extraction.ontology_version()
    cached = extraction_cache.get_cached(
        db, document_id=document.id, ontology_id=spec.id, version=version
    )
    if cached is not None:
        _replay_cached_extraction(db, builder, document, spec, cached)
        logger.info(
            "通用抽取用缓存 doc=%s 实体=%d 关系=%d（未调模型）",
            document.id, cached.entity_count, cached.relation_count,
        )
        return

    chunks = analysis_service.document_chunks(db, document)
    if not chunks:
        logger.warning(
            "通用抽取跳过文献 %s：没有分块（先 ensure_chunks）", document.id
        )
        return

    failed = 0
    entity_total = 0
    relation_total = 0
    # 缓存用的扁平结构（跨 chunk 去重后）
    cache_entities: dict[str, dict[str, Any]] = {}
    cache_relations: list[dict[str, Any]] = []
    dropped_total: dict[str, int] = {}

    for chunk in chunks:
        try:
            result = llm_extraction.extract_chunk(
                title=document.title, chunk=chunk.text
            )
        except llm_extraction.ExtractionError as exc:
            failed += 1
            logger.warning(
                "通用抽取单块失败 doc=%s chunk=%s：%s", document.id, chunk.id, exc
            )
            continue

        for reason, n in result.dropped.items():
            dropped_total[reason] = dropped_total.get(reason, 0) + n

        if not result.entities:
            continue

        for item in result.entities:
            cache_entities.setdefault(
                item.name, {"name": item.name, "type": item.type, "quote": item.quote}
            )
        for rel in result.relations:
            # quote 要能定位到源码，缓存里留原文，重放时才能算字符区间
            cache_relations.append(
                {
                    "subject": rel.subject,
                    "predicate": rel.predicate,
                    "object": rel.object,
                    "quote": rel.quote,
                    "confidence": rel.confidence,
                    "chunk_text": chunk.text,
                }
            )

    entity_total = len(cache_entities)
    relation_total = len(cache_relations)

    if failed and not entity_total:
        logger.warning(
            "通用抽取整篇无产出 doc=%s（%d/%d 块失败）", document.id, failed, len(chunks)
        )
    elif failed:
        logger.info(
            "通用抽取部分成功 doc=%s 实体=%d 关系=%d 失败块=%d/%d",
            document.id, entity_total, relation_total, failed, len(chunks),
        )

    # 无论成败都写缓存：失败的部分不重试，避免下次产生不同的结果
    extraction_cache.save(
        db,
        document_id=document.id,
        ontology_id=spec.id,
        version=version,
        entities=list(cache_entities.values()),
        relations=cache_relations,
        dropped=dropped_total,
    )

    _write_llm_result(db, builder, document, spec, cache_entities.values(), cache_relations)


def _write_llm_result(
    db: Session,
    builder: "_GraphBuilder",
    document: Document,
    spec: Any,
    entities: Any,
    relations: list[dict[str, Any]],
) -> None:
    """把抽取结果写进图谱（新建实体 + 连边）。缓存命中与新建模型都走这里。

    **共用一段写入逻辑**是刻意的：如果缓存重放走另一条路径，
    两条路径迟早会分叉（一边加字段另一边忘加），症状是「同一个结果，
    重抽和重放建出来的图不一样」——那种 bug 极难查。
    """
    from app.models.domain import SOURCE_LLM

    nodes: dict[str, GraphEntity] = {}
    for item in entities:
        name = item["name"]
        nodes[name] = builder.entity(
            db,
            entity_type=item["type"],
            name=name,
            attributes={"ontology": spec.id, "quote": item.get("quote", "")},
            document_id=document.id,
            source=SOURCE_LLM,
        )

    for rel in relations:
        subject = nodes.get(rel["subject"])
        obj = nodes.get(rel["object"])
        if subject is None or obj is None:      # parse 层已保证，双保险
            continue
        chunk_text = rel.get("chunk_text") or ""
        span = _locate_in_chunk(rel.get("quote", ""), chunk_text) if chunk_text else None
        evidence = _evidence_item(
            document=document,
            chunk_id=None,
            char_start=span[0] if span else 0,
            char_end=span[1] if span else len(chunk_text),
            text=rel.get("quote", ""),
        )
        builder.relate(
            subject,
            rel["predicate"],
            obj,
            confidence=rel.get("confidence", 0.6),
            evidence=evidence,
            # **必须显式传**：`relate` 的默认值是 lexicon（照顾历史调用点），
            # 漏传会让模型抽的边被标成词典来源 —— 用户看到「确定」的标签
            # 而实际是模型给的，这比不标还糟。
            source=SOURCE_LLM,
        )


def _replay_cached_extraction(
    db: Session,
    builder: "_GraphBuilder",
    document: Document,
    spec: Any,
    cached: Any,
) -> None:
    """重放缓存结果。走与新建相同的写入函数（见 `_write_llm_result` 的说明）。"""
    _write_llm_result(
        db, builder, document, spec, cached.entities, cached.relations
    )


def build_graph(
    db: Session,
    *,
    actor: User | None = None,
    documents: list[Document] | None = None,
    ontology_id: str | None = None,
    request: Request | None = None,
) -> dict[str, Any]:
    """整体重建知识图谱（派生数据，重建后计数一致）。

    人工锁定保护（避免「重建即丢失人工成果」）：
    1. **锁定实体**：不删除，并预置进构建缓存（按类型+归一化名命中，不产生重复行）；
       其人工维护的名称与属性保持不变，提及/文献计数按新语料重新累计；
    2. **锁定关系**：先按端点「类型+归一化名」快照，重建完成后重新挂载（端点消失则如实记为 dropped）；
    3. **合并映射**：重建后统一套用（source 名称 → target 名称），使人工合并跨重建持续生效。
    """
    started = time.perf_counter()

    if documents is None:
        documents = list(db.scalars(select(Document)).all())

    # 1) 快照：锁定实体 + 锁定关系（关系用「类型+归一化名」定位端点，避免重建后 id 失配）
    locked_entities = list(db.scalars(select(GraphEntity).where(GraphEntity.locked.is_(True))).all())
    locked_relation_snapshot = _snapshot_locked_relations(db)

    # 2) 删除未锁定数据（锁定实体保留原行）
    db.query(GraphRelation).delete()
    if locked_entities:
        db.query(GraphEntity).where(GraphEntity.id.not_in([item.id for item in locked_entities])).delete(
            synchronize_session=False
        )
    else:
        db.query(GraphEntity).delete()
    db.flush()

    builder = _GraphBuilder()
    # 预置锁定实体：命中同一 (类型, 归一化名) 时复用该行，不新建重复实体
    for entity in locked_entities:
        key = (entity.entity_type, entity.normalized_name)
        entity.mention_count = 0
        entity.document_count = 0
        builder.entities[key] = entity
        builder.documents[key] = set()
    documents_processed = 0

    for document in documents:
        documents_processed += 1

        # 本体分流（B9-5）：从 `if 金融 else 材料` 改成查表 + 兜底。
        #
        # 改造前这里只有两条路，第三学科（教育/医学/计算机/土木）掉进材料分支，
        # 实测抽出 0 个实体（`docs/B9_抽取基线.md`）。
        #
        # 现在 `for_document()` 按学科标签查注册表，查不到返回 generic（LLM 抽取）。
        # **加一个 llm 类新学科不用改这里** —— 注册一个 spec 就行。
        #
        # 边界（诚实说明）：lexicon 类新学科仍需加一个 builder，
        # 因为词典抽取的形状本来就因本体而异（材料要参数值和极性、金融只要词），
        # 强行统一会丢信息、破坏已有结果。
        spec = ontology_adapters.registry().for_document(
            document, ontology_id=ontology_id
        )
        builder.note_ontology(spec.id)

        if spec.extractor_kind == "llm":
            _build_llm_document(db, builder, document, spec)
            continue

        if spec.id == "corporate_finance":
            # 金融路径：一行未改（B9 约束 N2）
            _build_finance_document(db, builder, document)
            continue

        # 其余（目前只有 additive）走材料路径 —— 下面这段代码与改造前完全一致（约束 N1）
        analyses, _parameters = analysis_service.analyze_document(db, document)

        for chunk_analysis in analyses:
            chunk = chunk_analysis.chunk
            chunk_id = chunk.id
            base = chunk.char_start
            sentence_spans = split_sentences(chunk.text)

            material_entities = [
                builder.entity(
                    db,
                    entity_type=EntityType.material.value,
                    name=hit.canonical,
                    attributes={"category": _material_category(hit.canonical)},
                    document_id=document.id,
                )
                for hit in chunk_analysis.materials
            ]
            process_entities = [
                builder.entity(
                    db,
                    entity_type=EntityType.process.value,
                    name=hit.canonical,
                    attributes={"family": _process_family(hit.canonical)},
                    document_id=document.id,
                )
                for hit in chunk_analysis.processes
            ]

            parameter_entities = []
            parameter_positions = []
            for hit in chunk_analysis.parameters:
                entity = builder.entity(
                    db,
                    entity_type=EntityType.parameter.value,
                    name=hit.canonical,
                    attributes={"unit": hit.unit, "numeric": hit.value_min is not None},
                    document_id=document.id,
                )
                parameter_entities.append((entity, hit))
                parameter_positions.append((hit.char_start, (entity, hit)))

                value_label = _value_text(
                    unit=hit.unit,
                    value_min=hit.value_min,
                    value_max=hit.value_max,
                    text_value=hit.text_value,
                )
                if value_label is None:
                    continue

                # 粉末材料的「取值」本身就是材料实体（材料抽取器在同一分块里已经建过
                # AlSi10Mg 这类节点）。再建一个 parameter_value 只会得到
                # 「粉末材料=粉末材料 AlSi10Mg」这种与 material 实体重名的复合节点，
                # 也就是 S3 要断掉的源头 —— 直接连到材料实体上，has_value 的语义
                # （参数的取值是什么）不变，与 11 对归并后的库状态一致。
                if hit.canonical == "粉末材料":
                    value_entity = builder.entity(
                        db,
                        entity_type=EntityType.material.value,
                        name=value_label,
                        attributes={"category": _material_category(value_label)},
                        document_id=document.id,
                    )
                else:
                    value_entity = builder.entity(
                        db,
                        entity_type=EntityType.parameter_value.value,
                        name=f"{hit.canonical}={value_label}",
                        display=f"{hit.canonical} {value_label}",
                        attributes={
                            "parameter": hit.canonical,
                            "unit": hit.unit,
                            "value_min": hit.value_min,
                            "value_max": hit.value_max,
                            "confidence": hit.confidence,
                        },
                        document_id=document.id,
                    )
                builder.relate(
                    entity,
                    RelationPredicate.has_value.value,
                    value_entity,
                    confidence=hit.confidence,
                    evidence=_evidence_item(
                        document=document,
                        chunk_id=chunk_id,
                        char_start=base + hit.char_start,
                        char_end=base + hit.char_end,
                        text=hit.raw_text or value_label,
                    ),
                )

            defect_entities = []
            defect_positions = []
            for hit in chunk_analysis.defect_hits:
                entity = builder.entity(
                    db,
                    entity_type=EntityType.defect.value,
                    name=hit.canonical,
                    attributes={"category": hit.category},
                    document_id=document.id,
                )
                if hit.evidence_kind == "observed":
                    defect_entities.append(entity)
                defect_positions.append((hit.char_start, (entity, hit)))

            property_entities = []
            property_positions = []
            for hit in chunk_analysis.properties:
                entity = builder.entity(
                    db,
                    entity_type=EntityType.property.value,
                    name=hit.canonical,
                    attributes={"unit": hit.unit, "direction": hit.direction},
                    document_id=document.id,
                )
                property_entities.append(entity)
                property_positions.append((hit.char_start, (entity, hit)))
                if hit.value is not None:
                    value_label = _value_text(
                        unit=hit.unit,
                        value_min=hit.value,
                        value_max=hit.value_max,
                        text_value=None,
                    )
                    value_entity = builder.entity(
                        db,
                        entity_type=EntityType.property_value.value,
                        name=f"{hit.canonical}={value_label}",
                        display=f"{hit.canonical} {value_label}",
                        attributes={
                            "property": hit.canonical,
                            "unit": hit.unit,
                            "value": hit.value,
                            "value_max": hit.value_max,
                            "direction": hit.direction,
                        },
                        document_id=document.id,
                    )
                    builder.relate(
                        entity,
                        RelationPredicate.reported_value.value,
                        value_entity,
                        confidence=hit.confidence,
                        evidence=_evidence_item(
                            document=document,
                            chunk_id=chunk_id,
                            char_start=base + hit.char_start,
                            char_end=base + hit.char_end,
                            text=hit.sentence or value_label,
                        ),
                    )

            # 材料 → 工艺 → 参数（同分块共现）
            for material in material_entities:
                for process in process_entities:
                    builder.relate(
                        material,
                        RelationPredicate.uses_process.value,
                        process,
                        confidence=0.7,
                        evidence=_evidence_item(
                            document=document,
                            chunk_id=chunk_id,
                            char_start=base,
                            char_end=base + min(len(chunk.text), _SNIPPET),
                            text=chunk.text,
                        ),
                    )
                for entity, hit in parameter_entities:
                    builder.relate(
                        material,
                        RelationPredicate.has_parameter.value,
                        entity,
                        confidence=hit.confidence,
                        evidence=_evidence_item(
                            document=document,
                            chunk_id=chunk_id,
                            char_start=base + hit.char_start,
                            char_end=base + hit.char_end,
                            text=hit.raw_text or hit.canonical,
                        ),
                    )
                for defect in defect_entities:
                    builder.relate(
                        material,
                        RelationPredicate.exhibits_defect.value,
                        defect,
                        confidence=0.7,
                        evidence=_evidence_item(
                            document=document,
                            chunk_id=chunk_id,
                            char_start=base,
                            char_end=base + min(len(chunk.text), _SNIPPET),
                            text=chunk.text,
                        ),
                    )
                for prop in property_entities:
                    builder.relate(
                        material,
                        RelationPredicate.has_property.value,
                        prop,
                        confidence=0.7,
                        evidence=_evidence_item(
                            document=document,
                            chunk_id=chunk_id,
                            char_start=base,
                            char_end=base + min(len(chunk.text), _SNIPPET),
                            text=chunk.text,
                        ),
                    )

            for process in process_entities:
                for entity, hit in parameter_entities:
                    builder.relate(
                        process,
                        RelationPredicate.has_parameter.value,
                        entity,
                        confidence=hit.confidence,
                        evidence=_evidence_item(
                            document=document,
                            chunk_id=chunk_id,
                            char_start=base + hit.char_start,
                            char_end=base + hit.char_end,
                            text=hit.raw_text or hit.canonical,
                        ),
                    )

            # 参数 → 缺陷 / 性能：仅在**同一句**内连线，减少无依据的跨句关联
            param_buckets = _sentence_buckets(parameter_positions, sentence_spans)
            defect_buckets = _sentence_buckets(defect_positions, sentence_spans)
            property_buckets = _sentence_buckets(property_positions, sentence_spans)

            for index, (sentence_start, sentence_end, sentence_text) in enumerate(sentence_spans):
                params_here = param_buckets.get(index, [])
                if not params_here:
                    continue
                for entity, hit in params_here:
                    for defect_entity, defect_hit in defect_buckets.get(index, []):
                        polarity = _polarity_for(
                            sentence_text, suppressed=defect_hit.evidence_kind == "suppressed"
                        )
                        builder.relate(
                            entity,
                            _predicate_for(polarity, target_is_defect=True),
                            defect_entity,
                            polarity=polarity,
                            confidence=hit.confidence,
                            evidence=_evidence_item(
                                document=document,
                                chunk_id=chunk_id,
                                char_start=base + sentence_start,
                                char_end=base + sentence_end,
                                text=sentence_text,
                            ),
                        )
                    for prop_entity, prop_hit in property_buckets.get(index, []):
                        polarity = _polarity_for(sentence_text, suppressed=False)
                        builder.relate(
                            entity,
                            _predicate_for(polarity, target_is_defect=False),
                            prop_entity,
                            polarity=polarity,
                            confidence=min(hit.confidence, prop_hit.confidence),
                            evidence=_evidence_item(
                                document=document,
                                chunk_id=chunk_id,
                                char_start=base + sentence_start,
                                char_end=base + sentence_end,
                                text=sentence_text,
                            ),
                        )

    created_relations, _ = builder.flush_relations(db)
    db.flush()

    # 3) 恢复锁定关系（按端点名称重新挂载；端点已消失则如实记为 dropped）
    restored_relations, dropped_relations = _restore_locked_relations(db, locked_relation_snapshot)

    # 4) 套用合并映射（人工合并跨重建持续生效）
    merge_stats = apply_merge_mappings(db)

    entity_total = db.scalar(select(func.count()).select_from(GraphEntity)) or 0
    relation_total = db.scalar(select(func.count()).select_from(GraphRelation)) or 0
    duration_ms = int((time.perf_counter() - started) * 1000)

    build = GraphBuild(
        triggered_by=actor.id if actor else None,
        documents_processed=documents_processed,
        entities_created=builder.created,
        # 整体重建：不存在「更新」的实体，提及次数记在实体行的 mention_count 上
        entities_updated=0,
        relations_created=created_relations,
        relations_updated=0,
        entity_total=entity_total,
        relation_total=relation_total,
        duration_ms=duration_ms,
        status="success",
        # B9-8：本次构建的来源与本体分布（空时不写假 {}
        # —— 见迁移 0046 docstring：None 才是诚实的"没统计"）
        sources=builder.source_counts() or None,
        ontologies=dict(builder.ontology_counts) or None,
    )
    db.add(build)
    db.commit()
    db.refresh(build)

    if actor is not None:
        record_audit(
            db,
            action=AuditAction.graph_build,
            actor=actor,
            target_type="graph",
            target_id=build.id,
            detail={
                "documents": documents_processed,
                "entities": entity_total,
                "relations": relation_total,
                "duration_ms": duration_ms,
                "locked_entities_preserved": len(locked_entities),
                "locked_relations_restored": restored_relations,
                "locked_relations_dropped": dropped_relations,
                "merge_mappings_applied": merge_stats["applied"],
            },
            request=request,
        )

    return {
        "build_id": str(build.id),
        "documents_processed": documents_processed,
        "entities_created": builder.created,
        "relations_created": created_relations,
        "entity_total": entity_total,
        "relation_total": relation_total,
        "locked_entities_preserved": len(locked_entities),
        "locked_relations_restored": restored_relations,
        "locked_relations_dropped": dropped_relations,
        "merge_mappings_applied": merge_stats["applied"],
        "merge_relations_moved": merge_stats["relations_moved"],
        "duration_ms": duration_ms,
        # B9-8：前端构建完成提示要显示「多少来自词典、多少来自模型」
        "sources": builder.source_counts(),
        "ontologies": dict(builder.ontology_counts),
    }


def _material_category(name: str) -> str:
    spec = ontology.MATERIAL_INDEX.get(name.lower())
    return getattr(spec, "category", "") if spec else ""


def _process_family(name: str) -> str:
    spec = ontology.PROCESS_INDEX.get(name.lower())
    return getattr(spec, "family", "") if spec else ""


# --------------------------------------------------------------------------------------
# 查询与推理（FR5.3）
# --------------------------------------------------------------------------------------


def graph_stats(db: Session) -> dict[str, Any]:
    """图谱规模统计（实体按类型、关系按谓词）与最近一次构建记录。"""
    entity_rows = db.execute(
        select(GraphEntity.entity_type, func.count()).group_by(GraphEntity.entity_type)
    ).all()
    relation_rows = db.execute(
        select(GraphRelation.predicate, func.count()).group_by(GraphRelation.predicate)
    ).all()
    last_build = db.scalar(select(GraphBuild).order_by(GraphBuild.created_at.desc()))
    locked_entities = (
        db.scalar(
            select(func.count()).select_from(GraphEntity).where(GraphEntity.locked.is_(True))
        )
        or 0
    )
    locked_relations = (
        db.scalar(
            select(func.count()).select_from(GraphRelation).where(GraphRelation.locked.is_(True))
        )
        or 0
    )
    merge_mappings = db.scalar(select(func.count()).select_from(GraphMergeMapping)) or 0
    return {
        "entities_by_type": {row[0]: row[1] for row in entity_rows},
        "entity_total": sum(row[1] for row in entity_rows),
        "relations_by_predicate": {row[0]: row[1] for row in relation_rows},
        "relation_total": sum(row[1] for row in relation_rows),
        "locked_entities": locked_entities,
        "locked_relations": locked_relations,
        "merge_mappings": merge_mappings,
        "last_build": None
        if last_build is None
        else {
            "id": str(last_build.id),
            "documents_processed": last_build.documents_processed,
            "duration_ms": last_build.duration_ms,
            "created_at": last_build.created_at.isoformat(),
            # B9-8：历史记录（0046 之前）没有这两列，返回 None 让前端能区分
            # 「没统计」与「统计了但是 0」
            "sources": last_build.sources,
            "ontologies": last_build.ontologies,
        },
        # 当前实体的来源分布（实时算，与 last_build.sources 可能不同 ——
        # 后者是那次构建的快照，前者是现在的状态；手工改过来源时就会不一致）
        "sources_now": {
            row[0]: row[1]
            for row in db.execute(
                select(GraphEntity.source, func.count()).group_by(GraphEntity.source)
            ).all()
        },
        "entity_target": 1000,
        "note": (
            "图谱为文献抽取结果的派生视图，重新构建会整体重建（计数可复现）；"
            "人工锁定的实体与关系、以及合并映射会在重建后保留并重新套用"
        ),
    }


def _entity_statement(*, keyword: str | None = None, entity_type: str | None = None):
    """实体检索的筛选条件（不含分页）。

    与 `count_entities` 共用 —— 两边各写一遍的话，加新筛选项只改一处，
    分页器的总数就会算错（页数对不上，翻到最后是空的）。
    """
    statement = select(GraphEntity)
    if entity_type:
        statement = statement.where(GraphEntity.entity_type == entity_type)
    if keyword:
        pattern = f"%{_normalize(keyword)}%"
        statement = statement.where(
            GraphEntity.normalized_name.like(pattern) | GraphEntity.display_name.like(f"%{keyword}%")
        )
    return statement


def search_entities(
    db: Session,
    *,
    keyword: str | None = None,
    entity_type: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> list[GraphEntity]:
    """按关键词/类型检索实体（关键词匹配规范名与展示名）。

    `offset` 是 2026-12-09 加的：图谱共 **209 个实体**，前端写死 `limit: 100`，
    109 个在界面里检索不到。排序键 `(mention_count DESC, display_name)` 已经是
    确定的（display_name 兜底），所以翻页不会重复/漏行。
    """
    statement = _entity_statement(keyword=keyword, entity_type=entity_type)
    return list(
        db.scalars(
            statement.order_by(GraphEntity.mention_count.desc(), GraphEntity.display_name)
            .offset(max(0, offset))
            .limit(limit)
        ).all()
    )


def count_entities(
    db: Session, *, keyword: str | None = None, entity_type: str | None = None
) -> int:
    """符合筛选条件的实体总数（分页器用）。与 `search_entities` 共用 where。"""
    statement = _entity_statement(keyword=keyword, entity_type=entity_type)
    return int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)


def get_entity(db: Session, entity_id: uuid.UUID) -> GraphEntity:
    """按 id 取实体，不存在则 404。

    **读**：图谱实体详情，写路径是 `merge_entities` 等。
    """
    entity = db.get(GraphEntity, entity_id)
    if entity is None:
        raise ApiError(404, "ENTITY_NOT_FOUND", "图谱实体不存在")
    return entity


def entity_neighbors(
    db: Session, *, entity_id: uuid.UUID, limit: int = 50
) -> dict[str, Any]:
    """邻居查询：返回以该实体为主语/宾语的关系及对端实体。"""
    entity = get_entity(db, entity_id)
    outgoing = list(
        db.scalars(
            select(GraphRelation)
            .where(GraphRelation.subject_id == entity.id)
            .order_by(GraphRelation.support_count.desc())
            .limit(limit)
        ).all()
    )
    incoming = list(
        db.scalars(
            select(GraphRelation)
            .where(GraphRelation.object_id == entity.id)
            .order_by(GraphRelation.support_count.desc())
            .limit(limit)
        ).all()
    )
    other_ids = {row.object_id for row in outgoing} | {row.subject_id for row in incoming}
    others: dict[uuid.UUID, GraphEntity] = {}
    if other_ids:
        others = {
            item.id: item
            for item in db.scalars(select(GraphEntity).where(GraphEntity.id.in_(list(other_ids)))).all()
        }

    def brief(item: GraphEntity) -> dict[str, Any]:
        return {
            "id": str(item.id),
            "type": item.entity_type,
            "name": item.display_name,
            "mentions": item.mention_count,
        }

    def relation_brief(row: GraphRelation, other: GraphEntity | None) -> dict[str, Any]:
        return {
            "relation_id": str(row.id),
            "predicate": row.predicate,
            "polarity": row.polarity,
            "support_count": row.support_count,
            "confidence": row.confidence,
            "other": brief(other) if other else None,
        }

    return {
        "entity": brief(entity),
        "outgoing": [relation_brief(row, others.get(row.object_id)) for row in outgoing],
        "incoming": [relation_brief(row, others.get(row.subject_id)) for row in incoming],
    }


def _load_relations(db: Session, node_ids: list[uuid.UUID]) -> list[GraphRelation]:
    if not node_ids:
        return []
    return list(
        db.scalars(
            select(GraphRelation).where(
                GraphRelation.subject_id.in_(node_ids) | GraphRelation.object_id.in_(node_ids)
            )
        ).all()
    )


# --------------------------------------------------------------------------------------
# 实体模块与双向链接（人工可维护，FR5.3 增强）
# --------------------------------------------------------------------------------------


def _entity_brief(item: GraphEntity) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "type": item.entity_type,
        "name": item.display_name,
        "canonical_name": item.canonical_name,
        "mentions": item.mention_count,
        "documents": item.document_count,
        "locked": bool(item.locked),
        "lock_note": item.lock_note,
    }


def _relation_payload(
    row: GraphRelation,
    *,
    other: GraphEntity | None,
    direction: str,
    bidirectional: bool,
) -> dict[str, Any]:
    """关系载荷：统一携带方向、对端实体、证据与双向标记。"""
    return {
        "relation_id": str(row.id),
        "direction": direction,
        "predicate": row.predicate,
        "polarity": row.polarity,
        "support_count": row.support_count,
        "confidence": row.confidence,
        "bidirectional": bidirectional,
        "locked": bool(row.locked),
        "evidence": list(row.evidence or []),
        "other": _entity_brief(other) if other is not None else None,
    }


def entity_detail(db: Session, *, entity_id: uuid.UUID) -> dict[str, Any]:
    """实体详情：基本信息 + 属性 + 链接规模（含双向链接数）。"""
    entity = get_entity(db, entity_id)
    outgoing = list(
        db.scalars(select(GraphRelation).where(GraphRelation.subject_id == entity.id)).all()
    )
    incoming = list(
        db.scalars(select(GraphRelation).where(GraphRelation.object_id == entity.id)).all()
    )
    forward_targets = {row.object_id for row in outgoing}
    backward_sources = {row.subject_id for row in incoming}
    # 双向：既存在 本实体→对端，也存在 对端→本实体
    mutual = forward_targets & backward_sources
    return {
        "entity": _entity_brief(entity),
        "attributes": dict(entity.attributes or {}),
        "outgoing_count": len(outgoing),
        "incoming_count": len(incoming),
        "bidirectional_count": len(mutual),
        "degree": len(forward_targets | backward_sources),
        "created_at": entity.created_at.isoformat(),
        "updated_at": entity.updated_at.isoformat(),
    }


def entity_links(
    db: Session, *, entity_id: uuid.UUID, limit: int = 100
) -> dict[str, Any]:
    """实体链接全貌：正向链接（出边）与反向链接（入边 / backlinks），并标注双向。

    双向判定：对端实体与本实体之间存在**反向边**（本实体 → 对端实体）。
    """
    entity = get_entity(db, entity_id)
    outgoing = list(
        db.scalars(
            select(GraphRelation)
            .where(GraphRelation.subject_id == entity.id)
            .order_by(GraphRelation.support_count.desc(), GraphRelation.predicate)
            .limit(limit)
        ).all()
    )
    incoming = list(
        db.scalars(
            select(GraphRelation)
            .where(GraphRelation.object_id == entity.id)
            .order_by(GraphRelation.support_count.desc(), GraphRelation.predicate)
            .limit(limit)
        ).all()
    )

    forward_targets = {row.object_id for row in outgoing}
    backward_sources = {row.subject_id for row in incoming}
    others: dict[uuid.UUID, GraphEntity] = {}
    other_ids = forward_targets | backward_sources
    if other_ids:
        others = {
            item.id: item
            for item in db.scalars(
                select(GraphEntity).where(GraphEntity.id.in_(list(other_ids)))
            ).all()
        }

    forward = [
        _relation_payload(
            row,
            other=others.get(row.object_id),
            direction="out",
            bidirectional=row.object_id in backward_sources,
        )
        for row in outgoing
    ]
    backward = [
        _relation_payload(
            row,
            other=others.get(row.subject_id),
            direction="in",
            bidirectional=row.subject_id in forward_targets,
        )
        for row in incoming
    ]
    bidirectional_pairs = [item for item in forward if item["bidirectional"]]
    return {
        "entity": _entity_brief(entity),
        "attributes": dict(entity.attributes or {}),
        "forward": forward,
        "backward": backward,
        "bidirectional_count": len(bidirectional_pairs),
        "note": (
            "正向链接为本实体指向他者的关系；反向链接（backlinks）为指向本实体的关系；"
            "「双向」表示两个实体之间存在方向相反的关系对，可互相跳转"
        ),
    }


def _validate_entity_type(entity_type: str) -> str:
    if entity_type not in {item.value for item in EntityType}:
        allowed = ", ".join(item.value for item in EntityType)
        raise ApiError(400, "INVALID_ENTITY_TYPE", f"未知实体类型：{entity_type}；可选：{allowed}")
    return entity_type


def _validate_predicate(predicate: str) -> str:
    if predicate not in {item.value for item in RelationPredicate}:
        allowed = ", ".join(item.value for item in RelationPredicate)
        raise ApiError(400, "INVALID_PREDICATE", f"未知关系谓词：{predicate}；可选：{allowed}")
    return predicate


def create_entity(
    db: Session,
    *,
    actor: User,
    entity_type: str,
    display_name: str,
    attributes: dict[str, Any] | None = None,
    request: Request | None = None,
) -> GraphEntity:
    """人工新建实体（管理员）。同类型下同名实体已存在时明确报 409，不静默合并。"""
    _validate_entity_type(entity_type)
    name = display_name.strip()
    if not name:
        raise ApiError(400, "EMPTY_NAME", "实体名称不能为空")

    normalized = _normalize(name)
    existing = db.scalar(
        select(GraphEntity).where(
            GraphEntity.entity_type == entity_type, GraphEntity.normalized_name == normalized
        )
    )
    if existing is not None:
        raise ApiError(
            409,
            "ENTITY_EXISTS",
            f"同类型实体已存在：{existing.display_name}（如需合并请使用合并接口）",
            {"entity_id": str(existing.id)},
        )

    entity = GraphEntity(
        entity_type=entity_type,
        canonical_name=name,
        normalized_name=normalized,
        display_name=name,
        attributes=attributes or {"origin": "manual"},
    )
    db.add(entity)
    db.flush()
    record_audit(
        db,
        action=AuditAction.entity_create,
        actor=actor,
        target_type="graph_entity",
        target_id=entity.id,
        reason=f"人工新建实体 {name}",
        detail={"entity_type": entity_type, "attributes": attributes or {}},
        request=request,
    )
    db.commit()
    db.refresh(entity)
    return entity


def update_entity(
    db: Session,
    *,
    actor: User,
    entity_id: uuid.UUID,
    display_name: str | None = None,
    attributes: dict[str, Any] | None = None,
    request: Request | None = None,
) -> GraphEntity:
    """更新实体展示名或属性（管理员）。"""
    entity = get_entity(db, entity_id)
    changes: dict[str, Any] = {}

    if display_name is not None:
        name = display_name.strip()
        if not name:
            raise ApiError(400, "EMPTY_NAME", "实体名称不能为空")
        normalized = _normalize(name)
        conflict = db.scalar(
            select(GraphEntity).where(
                GraphEntity.entity_type == entity.entity_type,
                GraphEntity.normalized_name == normalized,
                GraphEntity.id != entity.id,
            )
        )
        if conflict is not None:
            raise ApiError(
                409,
                "ENTITY_EXISTS",
                f"同类型下已存在同名实体：{conflict.display_name}（如需合并请使用合并接口）",
                {"entity_id": str(conflict.id)},
            )
        changes["name"] = {"from": entity.display_name, "to": name}
        entity.display_name = name
        entity.canonical_name = name
        entity.normalized_name = normalized

    if attributes is not None:
        changes["attributes"] = {"from": dict(entity.attributes or {}), "to": attributes}
        entity.attributes = attributes

    if not changes:
        raise ApiError(400, "NO_CHANGES", "未提供任何可更新字段")

    record_audit(
        db,
        action=AuditAction.entity_update,
        actor=actor,
        target_type="graph_entity",
        target_id=entity.id,
        reason=f"更新实体 {entity.display_name}",
        detail=changes,
        request=request,
    )
    db.commit()
    db.refresh(entity)
    return entity


def delete_entity(
    db: Session, *, actor: User, entity_id: uuid.UUID, request: Request | None = None
) -> dict[str, Any]:
    """删除实体及其全部关系（管理员）；返回被清理的关系数，便于确认影响面。"""
    entity = get_entity(db, entity_id)
    was_locked = bool(entity.locked)
    entity_name = entity.display_name
    relations = _load_relations(db, [entity.id])
    removed = 0
    for relation in relations:
        db.delete(relation)
        removed += 1

    record_audit(
        db,
        action=AuditAction.entity_delete,
        actor=actor,
        target_type="graph_entity",
        target_id=entity.id,
        reason=f"删除实体 {entity_name}",
        detail={
            "entity_type": entity.entity_type,
            "relations_removed": removed,
            "was_locked": was_locked,
        },
        request=request,
    )
    db.delete(entity)
    db.commit()
    note = f"实体「{entity_name}」与其全部关系已删除"
    if was_locked:
        note += "（该实体原为人工锁定，删除后重建图谱会按文献重新生成，人工属性不再保留）"
    else:
        note += "；重建图谱会根据文献抽取结果重新生成"
    return {
        "deleted_entity_id": str(entity_id),
        "relations_removed": removed,
        "was_locked": was_locked,
        "note": note,
    }


def _repoint_relations(
    db: Session, *, source: GraphEntity, target: GraphEntity
) -> tuple[int, int]:
    """把 source 的关系改挂到 target：返回 (移入数, 去重丢弃数)。

    重复三元组会把支持度与证据并入既有边；合并产生的自环直接丢弃。
    """
    existing_keys = {
        (row.subject_id, row.predicate, row.object_id)
        for row in db.scalars(select(GraphRelation)).all()
    }
    moved = 0
    dropped = 0
    for relation in _load_relations(db, [source.id]):
        new_subject = target.id if relation.subject_id == source.id else relation.subject_id
        new_object = target.id if relation.object_id == source.id else relation.object_id
        if new_subject == new_object:
            db.delete(relation)
            dropped += 1
            continue
        key = (new_subject, relation.predicate, new_object)
        if key in existing_keys:
            keeper = db.scalar(
                select(GraphRelation).where(
                    GraphRelation.subject_id == new_subject,
                    GraphRelation.predicate == relation.predicate,
                    GraphRelation.object_id == new_object,
                )
            )
            if keeper is not None:
                keeper.support_count += relation.support_count
                merged_evidence = list(keeper.evidence or []) + [
                    item
                    for item in (relation.evidence or [])
                    if item not in (keeper.evidence or [])
                ]
                keeper.evidence = merged_evidence[: max(MAX_EVIDENCE, len(merged_evidence))]
                keeper.confidence = max(keeper.confidence, relation.confidence)
                # 任一来源被锁定则保留锁定语义，避免人工关系在重建后丢失
                keeper.locked = keeper.locked or relation.locked
            db.delete(relation)
            dropped += 1
            continue
        relation.subject_id = new_subject
        relation.object_id = new_object
        existing_keys.add(key)
        moved += 1
    return moved, dropped


def merge_entities(
    db: Session,
    *,
    actor: User,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    note: str | None = None,
    request: Request | None = None,
) -> dict[str, Any]:
    """合并实体（管理员）：把源实体的关系改挂到目标实体，合并属性与计数后删除源实体。

    - 重复三元组（改挂后与既有关系相同）直接丢弃，不产生重复边；
    - 自环（合并后 subject == object）丢弃；
    - 属性以目标为准，源中缺失的键补入；
    - 同时写入**合并映射**（source 名称 → target 名称）并锁定目标实体，
      使该合并跨「重建图谱」持续生效（映射可在映射列表中取消）。
    """
    if source_id == target_id:
        raise ApiError(400, "SAME_ENTITY", "源实体与目标实体不能相同")
    source = get_entity(db, source_id)
    target = get_entity(db, target_id)
    if source.entity_type != target.entity_type:
        raise ApiError(
            400,
            "TYPE_MISMATCH",
            f"只能合并同类型实体：{source.entity_type} ≠ {target.entity_type}",
        )

    moved, dropped = _repoint_relations(db, source=source, target=target)

    merged_attributes = {**(source.attributes or {}), **(target.attributes or {})}
    target.attributes = merged_attributes
    target.mention_count += source.mention_count
    target.document_count += source.document_count
    # 目标锁定：确保重建后目标实体仍在，合并映射才有落点
    target.locked = True
    if target.lock_note is None:
        target.lock_note = f"因合并「{source.display_name}」而入自动锁定"

    mapping = _upsert_merge_mapping(
        db,
        actor=actor,
        entity_type=source.entity_type,
        source_normalized_name=source.normalized_name,
        source_display_name=source.display_name,
        target_normalized_name=target.normalized_name,
        target_display_name=target.display_name,
        note=note,
    )

    record_audit(
        db,
        action=AuditAction.entity_merge,
        actor=actor,
        target_type="graph_entity",
        target_id=target.id,
        reason=f"合并实体 {source.display_name} → {target.display_name}",
        detail={
            "source_id": str(source.id),
            "source_name": source.display_name,
            "relations_moved": moved,
            "relations_dropped": dropped,
            "mapping_id": str(mapping.id),
            "target_locked": True,
        },
        request=request,
    )
    db.delete(source)
    db.commit()
    db.refresh(target)
    return {
        "target": _entity_brief(target),
        "merged_source": {"id": str(source_id), "name": source.display_name},
        "relations_moved": moved,
        "relations_dropped": dropped,
        "mapping_id": str(mapping.id),
        "target_locked": True,
        "note": "重复三元组与自环已丢弃；已写入合并映射并锁定目标实体，重建图谱后合并仍生效",
    }


def create_relation(
    db: Session,
    *,
    actor: User,
    subject_id: uuid.UUID,
    predicate: str,
    object_id: uuid.UUID,
    polarity: int = 0,
    confidence: float = 1.0,
    note: str | None = None,
    document_id: uuid.UUID | None = None,
    request: Request | None = None,
) -> GraphRelation:
    """人工新增关系（双向链接的构建入口，管理员）。重复三元组报 409。"""
    _validate_predicate(predicate)
    if subject_id == object_id:
        raise ApiError(400, "SELF_LOOP", "不能创建指向自身的关系")
    if polarity not in (-1, 0, 1):
        raise ApiError(400, "INVALID_POLARITY", "极性只能是 -1 / 0 / 1")
    if not 0.0 <= confidence <= 1.0:
        raise ApiError(400, "INVALID_CONFIDENCE", "置信度需在 [0, 1] 区间")

    subject = get_entity(db, subject_id)
    obj = get_entity(db, object_id)

    existing = db.scalar(
        select(GraphRelation).where(
            GraphRelation.subject_id == subject_id,
            GraphRelation.predicate == predicate,
            GraphRelation.object_id == object_id,
        )
    )
    if existing is not None:
        raise ApiError(
            409,
            "RELATION_EXISTS",
            f"关系已存在：{subject.display_name} —{predicate}→ {obj.display_name}",
            {"relation_id": str(existing.id)},
        )

    evidence: list[dict[str, Any]] = []
    if note or document_id:
        evidence.append(
            {
                "source": "manual",
                "note": note,
                "document_id": str(document_id) if document_id else None,
                "created_by": actor.email,
            }
        )

    relation = GraphRelation(
        subject_id=subject_id,
        object_id=object_id,
        predicate=predicate,
        polarity=polarity,
        confidence=confidence,
        support_count=1,
        evidence=evidence,
        # 人工创建即锁定：重建图谱时按端点名称重新挂载后保留
        locked=True,
    )
    db.add(relation)
    db.flush()
    record_audit(
        db,
        action=AuditAction.relation_create,
        actor=actor,
        target_type="graph_relation",
        target_id=relation.id,
        reason=f"人工新增关系 {subject.display_name} —{predicate}→ {obj.display_name}",
        detail={
            "subject_id": str(subject_id),
            "object_id": str(object_id),
            "predicate": predicate,
            "polarity": polarity,
        },
        request=request,
    )
    db.commit()
    db.refresh(relation)
    return relation


def delete_relation(
    db: Session, *, actor: User, relation_id: uuid.UUID, request: Request | None = None
) -> dict[str, Any]:
    """删除关系（管理员）；不存在时按 404 处理。"""
    relation = db.get(GraphRelation, relation_id)
    if relation is None:
        raise ApiError(404, "RELATION_NOT_FOUND", "图谱关系不存在")

    record_audit(
        db,
        action=AuditAction.relation_delete,
        actor=actor,
        target_type="graph_relation",
        target_id=relation.id,
        reason=f"删除关系 {relation.predicate}",
        detail={
            "subject_id": str(relation.subject_id),
            "object_id": str(relation.object_id),
        },
        request=request,
    )
    db.delete(relation)
    db.commit()
    return {"deleted_relation_id": str(relation_id), "note": "关系已删除（重建图谱会按文献重新生成）"}


def backlinks(
    db: Session, *, entity_id: uuid.UUID, limit: int = 100, limit_per_entity: int = 20
) -> dict[str, Any]:
    """反向链接（backlinks）视图：谁指向了本实体，并给出是否构成双向链接。"""
    data = entity_links(db, entity_id=entity_id, limit=limit)
    grouped: dict[str, dict[str, Any]] = {}
    for item in data["backward"]:
        other = item["other"]
        if other is None:
            continue
        bucket = grouped.setdefault(
            other["id"],
            {
                "entity": other,
                "relation_count": 0,
                "bidirectional": False,
                "relations": [],
            },
        )
        bucket["relation_count"] += 1
        bucket["bidirectional"] = bucket["bidirectional"] or item["bidirectional"]
        bucket["relations"].append(
            {
                "relation_id": item["relation_id"],
                "predicate": item["predicate"],
                "polarity": item["polarity"],
                "support_count": item["support_count"],
                "evidence": item["evidence"][:1],
            }
        )

    items = sorted(
        grouped.values(), key=lambda row: (-row["relation_count"], row["entity"]["name"])
    )[:limit_per_entity]
    return {
        "entity": data["entity"],
        "backlink_count": len(grouped),
        "bidirectional_count": data["bidirectional_count"],
        "backlinks": items,
        "note": "反向链接按来源实体聚合；bidirectional=true 表示本实体也指向该来源，可双向跳转",
    }


# --------------------------------------------------------------------------------------
# 人工锁定与合并映射（FR5.3 增强：让人工维护成果跨「重建图谱」存活）
# --------------------------------------------------------------------------------------


def set_entity_lock(
    db: Session,
    *,
    actor: User,
    entity_id: uuid.UUID,
    locked: bool,
    note: str | None = None,
    request: Request | None = None,
) -> GraphEntity:
    """锁定/解锁实体（管理员）。锁定后重建图谱会保留该实体及其人工属性。"""
    entity = get_entity(db, entity_id)
    if locked == bool(entity.locked) and (note is None or note == entity.lock_note):
        raise ApiError(400, "NO_CHANGES", f"实体锁状态已是 {'锁定' if locked else '未锁定'}")

    entity.locked = locked
    entity.lock_note = note if locked else None
    record_audit(
        db,
        action=AuditAction.entity_lock if locked else AuditAction.entity_unlock,
        actor=actor,
        target_type="graph_entity",
        target_id=entity.id,
        reason=f"{'锁定' if locked else '解锁'}实体 {entity.display_name}",
        detail={"locked": locked, "note": entity.lock_note},
        request=request,
    )
    db.commit()
    db.refresh(entity)
    return entity


def set_relation_lock(
    db: Session,
    *,
    actor: User,
    relation_id: uuid.UUID,
    locked: bool,
    request: Request | None = None,
) -> GraphRelation:
    """锁定/解锁关系（管理员）。锁定后重建图谱会按端点名称重新挂载并保留该关系。"""
    relation = db.get(GraphRelation, relation_id)
    if relation is None:
        raise ApiError(404, "RELATION_NOT_FOUND", "图谱关系不存在")
    relation.locked = locked
    record_audit(
        db,
        action=AuditAction.relation_lock if locked else AuditAction.relation_unlock,
        actor=actor,
        target_type="graph_relation",
        target_id=relation.id,
        reason=f"{'锁定' if locked else '解锁'}关系 {relation.predicate}",
        detail={"locked": locked},
        request=request,
    )
    db.commit()
    db.refresh(relation)
    return relation


def list_merge_mappings(db: Session, *, limit: int = 200) -> list[GraphMergeMapping]:
    """合并映射列表（管理员）：每个映射代表一条「source 名称 → target 名称」的持久化合并。"""
    return list(
        db.scalars(
            select(GraphMergeMapping)
            .order_by(GraphMergeMapping.created_at.desc())
            .limit(min(limit, 500))
        ).all()
    )


def delete_merge_mapping(
    db: Session, *, actor: User, mapping_id: uuid.UUID, request: Request | None = None
) -> dict[str, Any]:
    """取消合并映射（管理员）：取消后重建图谱不再自动合并该组实体。"""
    mapping = db.get(GraphMergeMapping, mapping_id)
    if mapping is None:
        raise ApiError(404, "MAPPING_NOT_FOUND", "合并映射不存在")

    record_audit(
        db,
        action=AuditAction.merge_mapping_delete,
        actor=actor,
        target_type="graph_merge_mapping",
        target_id=mapping.id,
        reason=f"取消合并映射 {mapping.source_display_name} → {mapping.target_display_name}",
        detail={
            "entity_type": mapping.entity_type,
            "source": mapping.source_display_name,
            "target": mapping.target_display_name,
        },
        request=request,
    )
    db.delete(mapping)
    db.commit()
    return {
        "deleted_mapping_id": str(mapping_id),
        "note": "映射已取消；已合并的关系不会自动还原，下次重建图谱时不再套用该映射",
    }


def _upsert_merge_mapping(
    db: Session,
    *,
    actor: User | None,
    entity_type: str,
    source_normalized_name: str,
    source_display_name: str,
    target_normalized_name: str,
    target_display_name: str,
    note: str | None = None,
) -> GraphMergeMapping:
    """写入或更新合并映射（同一 source 再次合并时覆盖，避免重复累积）。"""
    mapping = db.scalar(
        select(GraphMergeMapping).where(
            GraphMergeMapping.entity_type == entity_type,
            GraphMergeMapping.source_normalized_name == source_normalized_name,
        )
    )
    if mapping is None:
        mapping = GraphMergeMapping(
            entity_type=entity_type,
            source_normalized_name=source_normalized_name,
            source_display_name=source_display_name,
            target_normalized_name=target_normalized_name,
            target_display_name=target_display_name,
            created_by=actor.id if actor else None,
            note=note,
        )
        db.add(mapping)
    else:
        mapping.source_display_name = source_display_name
        mapping.target_normalized_name = target_normalized_name
        mapping.target_display_name = target_display_name
        if note is not None:
            mapping.note = note
    db.flush()
    return mapping


def _resolve_by_name(
    db: Session, *, entity_type: str | None, normalized_name: str
) -> GraphEntity | None:
    """按（类型 +）归一化名解析实体。

    `entity_type=None` 表示不过滤类型 —— 用于跨类型归并的 target 解析
    （如 parameter_value「粉末材料 AlSi10Mg」→ material「粉末材料 AlSi10Mg」，
    2026-11-21 扩展，组员B T2 的 11 条映射属于此类）。source 解析不放宽：
    定位必须精确，放宽会把同名异型实体误当 source。"""
    if entity_type is None:
        return db.scalar(
            select(GraphEntity).where(GraphEntity.normalized_name == normalized_name)
        )
    return db.scalar(
        select(GraphEntity).where(
            GraphEntity.entity_type == entity_type,
            GraphEntity.normalized_name == normalized_name,
        )
    )


def apply_merge_mappings(db: Session) -> dict[str, int]:
    """套用全部合并映射：把 source 实体的关系改挂到 target 并删除 source。

    安全性：
    - target 不存在则跳过（不改动数据，计入 skipped，不静默丢失映射）；
    - source 与 target 为同一实体则跳过；
    - 按 source 名称做**链式解析**并带环检测，支持 A→B→C 的人工合并链；
    - **支持跨类型归并**（2026-11-21）：target 先按映射记录的类型解析，查不到
      再全表按名称解析 —— 覆盖 parameter_value「粉末材料 AlSi10Mg」→ material
      这类抽取器把参数值槽位误立成实体的情况。source 解析始终严格按类型。
    """
    mappings = list(db.scalars(select(GraphMergeMapping)).all())
    applied = 0
    skipped = 0
    relations_moved = 0
    relations_dropped = 0
    merged_names: list[str] = []

    for mapping in mappings:
        source = _resolve_by_name(
            db,
            entity_type=mapping.entity_type,
            normalized_name=mapping.source_normalized_name,
        )
        if source is None:
            skipped += 1
            continue

        # 链式解析目标：沿映射继续跟进，避免 A→B、B→C 只做一步
        target_norm = mapping.target_normalized_name
        visited: set[str] = {mapping.source_normalized_name}
        target = _resolve_by_name(db, entity_type=mapping.entity_type, normalized_name=target_norm)
        if target is None:
            # 跨类型归并：映射记录的是 source 的类型，target 可能是其他类型
            target = _resolve_by_name(db, entity_type=None, normalized_name=target_norm)
        while target is not None:
            follow = db.scalar(
                select(GraphMergeMapping).where(
                    GraphMergeMapping.source_normalized_name == target.normalized_name,
                )
            )
            if follow is None or follow.target_normalized_name in visited:
                break
            visited.add(target.normalized_name)
            next_target = _resolve_by_name(
                db,
                entity_type=None,
                normalized_name=follow.target_normalized_name,
            )
            if next_target is None:
                break
            target = next_target

        if target is None or target.id == source.id:
            skipped += 1
            continue

        moved, dropped = _repoint_relations(db, source=source, target=target)
        target.mention_count += source.mention_count
        target.document_count += source.document_count
        target.locked = True
        merged_names.append(source.display_name)
        db.delete(source)
        db.flush()
        applied += 1
        relations_moved += moved
        relations_dropped += dropped

    return {
        "applied": applied,
        "skipped": skipped,
        "relations_moved": relations_moved,
        "relations_dropped": relations_dropped,
        "entities_merged": len(merged_names),
    }


def _snapshot_locked_relations(db: Session) -> list[dict[str, Any]]:
    """快照锁定关系：端点用「类型 + 归一化名」记录，重建后按名称重新定位。"""
    rows = list(db.scalars(select(GraphRelation).where(GraphRelation.locked.is_(True))).all())
    if not rows:
        return []

    entity_ids = {row.subject_id for row in rows} | {row.object_id for row in rows}
    entities = {
        item.id: item
        for item in db.scalars(select(GraphEntity).where(GraphEntity.id.in_(list(entity_ids)))).all()
    }

    snapshot: list[dict[str, Any]] = []
    for row in rows:
        subject = entities.get(row.subject_id)
        obj = entities.get(row.object_id)
        if subject is None or obj is None:
            continue
        snapshot.append(
            {
                "subject_type": subject.entity_type,
                "subject_norm": subject.normalized_name,
                "object_type": obj.entity_type,
                "object_norm": obj.normalized_name,
                "predicate": row.predicate,
                "polarity": row.polarity,
                "confidence": row.confidence,
                "support_count": row.support_count,
                "evidence": list(row.evidence or []),
            }
        )
    return snapshot


def _restore_locked_relations(
    db: Session, snapshot: list[dict[str, Any]]
) -> tuple[int, int]:
    """恢复锁定关系：返回 (恢复数, 因端点缺失丢弃数)。已存在的同三元组并入支持度与证据。"""
    if not snapshot:
        return 0, 0

    restored = 0
    dropped = 0
    for item in snapshot:
        subject = _resolve_by_name(
            db, entity_type=item["subject_type"], normalized_name=item["subject_norm"]
        )
        obj = _resolve_by_name(
            db, entity_type=item["object_type"], normalized_name=item["object_norm"]
        )
        if subject is None or obj is None or subject.id == obj.id:
            dropped += 1
            continue

        existing = db.scalar(
            select(GraphRelation).where(
                GraphRelation.subject_id == subject.id,
                GraphRelation.predicate == item["predicate"],
                GraphRelation.object_id == obj.id,
            )
        )
        if existing is not None:
            existing.locked = True
            existing.support_count += item["support_count"]
            merged_evidence = list(existing.evidence or []) + [
                ev for ev in item["evidence"] if ev not in (existing.evidence or [])
            ]
            existing.evidence = merged_evidence[: max(MAX_EVIDENCE, len(merged_evidence))]
            existing.confidence = max(existing.confidence, item["confidence"])
        else:
            db.add(
                GraphRelation(
                    subject_id=subject.id,
                    object_id=obj.id,
                    predicate=item["predicate"],
                    polarity=item["polarity"],
                    confidence=item["confidence"],
                    support_count=item["support_count"],
                    evidence=item["evidence"],
                    locked=True,
                )
            )
        restored += 1

    db.flush()
    return restored, dropped


def find_paths(
    db: Session, *, source_id: uuid.UUID, target_id: uuid.UUID, max_hops: int = MAX_PATH_HOPS, limit: int = 5
) -> list[dict[str, Any]]:
    """路径查询（BFS，最多 3 跳），返回带谓词与极性的路径。"""
    if source_id == target_id:
        return []
    hops = max(1, min(max_hops, 6))
    queue: deque[tuple[uuid.UUID, list[tuple[str, int]], list[uuid.UUID]]] = deque(
        [(source_id, [], [source_id])]
    )
    results: list[dict[str, Any]] = []
    visited_depth: dict[uuid.UUID, int] = {source_id: 0}

    while queue and len(results) < limit:
        node, edges, path = queue.popleft()
        depth = len(edges)
        if depth >= hops:
            continue
        for relation in _load_relations(db, [node]):
            forward = relation.subject_id == node
            nxt = relation.object_id if forward else relation.subject_id
            if nxt in path:
                continue
            new_depth = depth + 1
            if visited_depth.get(nxt, 99) < new_depth:
                continue
            visited_depth[nxt] = new_depth
            new_edges = edges + [(relation.predicate, relation.polarity)]
            new_path = path + [nxt]
            if nxt == target_id:
                results.append(
                    {"hops": new_depth, "edges": new_edges, "path": new_path}
                )
                continue
            queue.append((nxt, new_edges, new_path))

    entities = {
        item.id: item
        for item in db.scalars(
            select(GraphEntity).where(GraphEntity.id.in_([source_id, target_id]))
        ).all()
    }
    source_name = entities[source_id].display_name if source_id in entities else ""
    target_name = entities[target_id].display_name if target_id in entities else ""
    return [
        {
            "hops": item["hops"],
            "edges": [{"predicate": predicate, "polarity": polarity} for predicate, polarity in item["edges"]],
            "path": [str(node) for node in item["path"]],
            "source": source_name,
            "target": target_name,
        }
        for item in results
    ]


def infer_material_profile(db: Session, *, entity_id: uuid.UUID) -> dict[str, Any]:
    """推理式连接：把某材料相关的工艺/参数/缺陷/性能聚合成画像。"""
    entity = get_entity(db, entity_id)
    if entity.entity_type != EntityType.material.value:
        raise ApiError(422, "NOT_A_MATERIAL", "该实体不是材料，无法生成材料画像")

    relations = list(
        db.scalars(
            select(GraphRelation)
            .where(GraphRelation.subject_id == entity.id)
            .order_by(GraphRelation.support_count.desc())
        ).all()
    )
    object_ids = {row.object_id for row in relations}
    others: dict[uuid.UUID, GraphEntity] = {}
    if object_ids:
        others = {
            item.id: item
            for item in db.scalars(select(GraphEntity).where(GraphEntity.id.in_(list(object_ids)))).all()
        }

    profile: dict[str, list[dict[str, Any]]] = {
        "processes": [],
        "parameters": [],
        "defects": [],
        "properties": [],
    }
    bucket_map = {
        RelationPredicate.uses_process.value: "processes",
        RelationPredicate.has_parameter.value: "parameters",
        RelationPredicate.exhibits_defect.value: "defects",
        RelationPredicate.has_property.value: "properties",
    }
    for row in relations:
        bucket = bucket_map.get(row.predicate)
        if bucket is None:
            continue
        other = others.get(row.object_id)
        profile[bucket].append(
            {
                "name": other.display_name if other else "",
                "support_count": row.support_count,
                "evidence": row.evidence[:2],
            }
        )
    return {"material": entity.display_name, "profile": profile}


def infer_parameter_effects(db: Session, *, keyword: str) -> dict[str, Any]:
    """推理式聚合：某工艺参数对缺陷/性能的作用（净极性 + 支持度）。"""
    entities = search_entities(db, keyword=keyword, limit=20)
    parameter_ids = [item.id for item in entities if item.entity_type == EntityType.parameter.value]
    if not parameter_ids:
        return {"parameter": keyword, "defects": [], "properties": [], "note": "图谱中没有匹配的参数实体"}

    relations = list(
        db.scalars(select(GraphRelation).where(GraphRelation.subject_id.in_(parameter_ids))).all()
    )
    target_ids = {row.object_id for row in relations}
    targets: dict[uuid.UUID, GraphEntity] = {}
    if target_ids:
        targets = {
            item.id: item
            for item in db.scalars(select(GraphEntity).where(GraphEntity.id.in_(list(target_ids)))).all()
        }

    defects: dict[str, dict[str, Any]] = {}
    properties: dict[str, dict[str, Any]] = {}
    for row in relations:
        target = targets.get(row.object_id)
        if target is None:
            continue
        if target.entity_type == EntityType.defect.value:
            bucket = defects
        elif target.entity_type == EntityType.property.value:
            bucket = properties
        else:
            continue
        entry = bucket.setdefault(
            target.display_name,
            {
                "name": target.display_name,
                "support_count": 0,
                "polarity": 0,
                "positive_edges": 0,
                "negative_edges": 0,
                "evidence": [],
            },
        )
        entry["support_count"] += row.support_count
        entry["polarity"] += row.polarity * row.support_count
        if row.polarity > 0:
            entry["positive_edges"] += 1
        elif row.polarity < 0:
            entry["negative_edges"] += 1
        if len(entry["evidence"]) < 2:
            entry["evidence"].extend(row.evidence[:1])

    def finalize(bucket: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        result = []
        for entry in bucket.values():
            entry["net_polarity"] = 0 if entry["polarity"] == 0 else (1 if entry["polarity"] > 0 else -1)
            # 文献间方向不一致时如实标注冲突，提醒人工复核，而不是给出一个「净结论」
            entry["conflict"] = entry["positive_edges"] > 0 and entry["negative_edges"] > 0
            result.append(entry)
        return sorted(result, key=lambda item: -item["support_count"])

    return {
        "parameter": keyword,
        "defects": finalize(defects),
        "properties": finalize(properties),
        "note": (
            "净极性 = Σ(边极性 × 支持次数)：1 表示总体提升/加剧，−1 表示总体抑制/降低；"
            "极性由句子级影响词表判定（非因果结论），冲突证据会在 conflict 标记中提示"
        ),
    }


__all__ = [
    "build_graph",
    "entity_neighbors",
    "find_paths",
    "get_entity",
    "graph_stats",
    "infer_material_profile",
    "infer_parameter_effects",
    "search_entities",
]
