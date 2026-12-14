"""实验对比（菜单 #6 右栏）：把我的实验值，和文献里同一指标的数值并列。

核心算法全部复用 `services/extract.py`，这里只做「按指标名取文献材料 → 调抽取 →
调对齐」的编排，不重写任何抽取逻辑。

两条硬性原则：
1. **宁可空，不可编**：抽不到就返回空列表，页面上明确显示「文献中未找到」，
   不用模型猜一个数填上去；
2. **文献值的来源必须可回溯**：每条都带 `quote`（原文片段）与所在文献，
   答辩时能点开原句核对。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.document import Document
from app.models.experiment import ExperimentRecord
from app.models.user import User, UserRole
from app.services import chunking, extract, library

logger = logging.getLogger(__name__)

# 单次对比最多扫多少篇文献。太多会慢，太少又缺样本；
# 库里目前 88 篇、0 篇有全文，实际多是摘要级分块，20 篇足够覆盖。
MAX_DOCUMENTS = 20

# 抽取准确率（人工逐条判读结果，2026-11-14 重跑）。
# 数字来自把全库抽出的每一条都摊开、对着原文判定对错，明细见
# `docs/抽取准确率校验.md`。改了抽取规则或语料就要重新跑一遍并更新这里的数字。
#
# 分两个口径，因为演示文献是人造的、不代表真实语料的抽取难度：
#   全库（含项目自建演示文献）：94.9%（129/136）
#   仅真实抓取的文献（PDF 全文块）：94.5%（104/110）
# 页面上报全库口径（那是用户实际看到的库），括号里注明真实文献的单独数字。
EXTRACTION_ACCURACY = "94.9%（129/136 条）"
EXTRACTION_ACCURACY_REAL = "94.5%（104/110 条）"
EXTRACTION_ACCURACY_DATE = "2026-11-14"

_EXTRACTION_CAVEAT = (
    f"文献数值由规则自动抽取，人工校验准确率约 {EXTRACTION_ACCURACY}"
    f"（仅统计真实抓取的文献为 {EXTRACTION_ACCURACY_REAL}；"
    f"校验日期 {EXTRACTION_ACCURACY_DATE}），"
    "偶有把相邻指标的值抽错的情况；表中每条都附了原文片段，引用前请点开核对。"
)

# 每篇最多看多少块：摘要级文献通常 1~3 块，全文级会更多但不必全看。
MAX_CHUNKS_PER_DOC = 40

# ---- 语义方向校验 ----
# extract 是按「指标词 + 附近数值」抽的，不判断数值到底是这个指标还是它的反面。
# 实测踩到的真实误匹配：原文 "The prediction error of peak temperature is less than
# 2.5%"，指标词命中 accuracy（准确率），把「误差 2.5%」抽成了「准确率 2.5%」——
# 误差与准确率语义相反，直接展示会让人把好结果读成坏结果。
#
# 这里不改 extract 的抽取逻辑（它有独立测试、是既有资产），只在把值交给用户前
# 做一层方向校验：正向指标词的附近若出现反面词，这条不采信。
_POSITIVE_METRICS = ("准确率", "精度", "准确度", "回收率", "有效率")
_NEGATIVE_WORDS = (
    "error",
    "errors",
    "deviation",
    "uncertainty",
    "误差",
    "偏差",
    "不确定度",
    "mistake",
)


def _has_direction_conflict(metric: str, quote: str) -> bool:
    """判断抽到的数值是否其实是该指标的「反面」（如误差被当成准确率）。"""
    if metric not in _POSITIVE_METRICS:
        return False
    lowered = quote.lower()
    return any(w in lowered for w in _NEGATIVE_WORDS)


def _build_synonym_map() -> dict[str, str]:
    """同义词 → 规范指标名。

    用于把用户写的指标名对齐到抽取器使用的规范名。
    否则用户填「致密度」、抽取器输出「相对密度」，两边永远匹配不上。
    """
    mapping: dict[str, str] = {}
    for canonical, _units, synonyms in extract._METRIC_LEXICON:  # noqa: SLF001
        mapping[canonical] = canonical
        for syn in synonyms:
            mapping[syn] = canonical
    return mapping


_SYNONYM_MAP = _build_synonym_map()


def _canonical_metric(name: str) -> str:
    """把用户写的指标名归一到规范名；认不出就原样返回。"""
    key = name.strip()
    if not key:
        return key
    return _SYNONYM_MAP.get(key) or _SYNONYM_MAP.get(key.lower()) or key


def _normalize_mine(mine: dict[str, Any]) -> dict[str, Any]:
    """把用户的 metrics_key 键名归一化，与文献抽取结果对齐。

    重名时保留第一个——两个不同的写法撞到同一规范名，
    说明用户自己录重了，不必替他做加法。
    """
    out: dict[str, Any] = {}
    for name, value in mine.items():
        canonical = _canonical_metric(str(name))
        if canonical not in out:
            out[canonical] = value
    return out


def _load_chunks(
    db: Session, document: Document
) -> list[dict[str, Any]]:
    """取某篇文献的分块，转成 extract 需要的 dict 形态。

    **已有分块就直接用，不重建。** `chunking.build_chunks` 是「先删再建」语义
    （见其 docstring），无条件调用会：
    - 每次对比都白删一遍 254 个分块再重建，慢且触发外键约束报错；
    - 在并发或嵌套事务下把别人的索引删掉。
    所以只在真的没有分块时才补建。
    """
    try:
        if chunking.chunk_count(db, document.id) == 0:
            chunking.build_chunks(db, document)
    except Exception as exc:  # noqa: BLE001 - 单篇失败不该拖垮整次对比
        logger.warning("文献 %s 建分块失败，跳过：%s", document.id, exc)
        return []

    try:
        rows = chunking.list_chunks(db, document.id, limit=MAX_CHUNKS_PER_DOC)
    except Exception as exc:  # noqa: BLE001
        logger.warning("文献 %s 读取分块失败，跳过：%s", document.id, exc)
        return []

    return [
        {
            "id": str(row.id),
            "chunk_index": row.chunk_index,
            "text": row.text,
        }
        for row in rows
    ]


def compare(
    db: Session,
    *,
    user: User,
    record: ExperimentRecord,
    document_ids: list[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """把我的实验指标与指定文献的数值做对比。

    Args:
        document_ids: 要对比的文献。为空时自动取当前用户可见的最近文献。

    Returns:
        {
          "record_id": str,
          "rows": [ {metric, mine, unit, literature: [...], delta, delta_pct} ],
          "documents": [ {id, title, year, chunk_count} ],
          "notes": [str],   # 给用户看的提示，如「文献中未找到该指标」
        }
    """
    if record.owner_id != user.id and user.role != UserRole.admin:
        raise ApiError(404, "EXPERIMENT_NOT_FOUND", "实验记录不存在")

    mine: dict[str, Any] = _normalize_mine(dict(record.metrics_key or {}))
    if not mine:
        return {
            "record_id": str(record.id),
            "rows": [],
            "documents": [],
            "notes": ["这条实验记录没有可对比的数值指标（指标值需为数字）"],
        }

    # 选文献
    if document_ids:
        documents: list[Document] = []
        for did in document_ids[:MAX_DOCUMENTS]:
            try:
                doc = library.get_visible(db, user, did)
            except ApiError:
                # 越权或不存在的 id 跳过，不整体失败
                logger.info("对比时跳过不可见文献 %s", did)
                continue
            documents.append(doc)
    else:
        documents = _recent_visible_documents(db, user)

    if not documents:
        # 没有可对比文献时仍要返回「我的指标」行——
        # 返回空 rows 会让用户以为实验记录本身有问题。
        rows = extract.compare_with_record(mine, [])
        return {
            "record_id": str(record.id),
            "rows": rows,
            "documents": [],
            # 准确率提示始终带上：用户加了文献再对比时同样适用，
            # 不必等到有数据才告知「这个数值可能不准」
            "notes": [
                "没有可用作对比的文献，请先在文献库中添加",
                _EXTRACTION_CAVEAT,
            ],
        }

    # 逐篇抽指标
    all_metrics: list[extract.ExtractedMetric] = []
    used_docs: list[dict[str, Any]] = []
    dropped = 0
    for doc in documents:
        chunks = _load_chunks(db, doc)
        if not chunks:
            continue
        found = extract.extract_metrics(chunks)
        if not found:
            continue

        kept = []
        for m in found:
            if _has_direction_conflict(m.metric, m.quote):
                dropped += 1
                logger.info(
                    "剔除方向冲突的文献值 metric=%s value=%s unit=%s",
                    m.metric,
                    m.value,
                    m.unit,
                )
                continue
            # 文献侧指标名也归一到规范名，与 _normalize_mine 对齐。
            # extract 通常已输出规范名，这里做幂等兜底——
            # 少这一步时，「致密度」与「相对密度」会各占一行、彼此匹配不上。
            m.metric = _canonical_metric(m.metric)
            kept.append(m)

        if not kept:
            continue
        all_metrics.extend(kept)
        used_docs.append(
            {
                "id": str(doc.id),
                "title": doc.title,
                "year": doc.year,
                "chunk_count": len(chunks),
                "metric_hits": len(kept),
            }
        )

    rows = extract.compare_with_record(mine, all_metrics)

    notes: list[str] = []
    hit = sum(1 for r in rows if r.get("literature"))
    if not all_metrics:
        # 两种原因要分开说，别让用户以为「库里没数据」：
        # 1. 有全文但词表不覆盖这个学科（金融指标如回归系数、显著性水平）——
        #    2026-11-16 实测：需求方那篇金融论文有全文、有数值，但抽取词表只认材料类指标，
        #    所以这里一条都抽不到。说成「没有全文」是错的。
        # 2. 真的只有摘要没有全文。
        with_fulltext = sum(1 for d in documents if d.file_key)
        if with_fulltext:
            notes.append(
                f"所选的 {len(documents)} 篇文献里有 {with_fulltext} 篇带全文，"
                "但数值抽取的词表目前覆盖材料类指标（致密度、抗拉强度、孔隙率等）；"
                "金融类指标（回归系数、显著性水平、样本量）还没有对应词条，所以没能抽到数值。"
            )
        else:
            notes.append(
                "所选文献里没有抽取到任何数值指标。"
                "库里多数文献只有摘要、没有全文数值，这是数据侧的客观限制。"
            )
    elif hit == 0:
        notes.append(
            "文献里抽到了数值，但指标名和你的实验指标对不上。"
            "可以把实验指标名改成文献里出现的叫法（如「致密度」）再试。"
        )
    elif hit < len(rows):
        notes.append(f"{len(rows) - hit} 项指标在文献里没有找到对应数值，已标为「无」。")

    if dropped:
        notes.append(
            f"另有 {dropped} 处数值因原文语义与指标名不符被剔除"
            "（例如原文写的是「误差 2.5%」，不能当作「准确率 2.5%」）。"
        )

    notes.append(_EXTRACTION_CAVEAT)

    logger.info(
        "实验对比 record=%s 文献=%d 抽取指标=%d 命中=%d",
        record.id,
        len(used_docs),
        len(all_metrics),
        hit,
    )

    return {
        "record_id": str(record.id),
        "rows": rows,
        "documents": used_docs,
        "notes": notes,
    }


def _recent_visible_documents(db: Session, user: User) -> list[Document]:
    """没指定文献时，取当前用户可见的最近若干篇。"""
    from sqlalchemy import or_, select

    from app.models.document import DocumentVisibility

    stmt = (
        select(Document)
        .where(
            or_(
                Document.owner_id == user.id,
                Document.visibility != DocumentVisibility.private,
            )
        )
        .order_by(Document.created_at.desc())
        .limit(MAX_DOCUMENTS)
    )
    return list(db.execute(stmt).scalars().all())
