"""开题报告组装（P3，2026-12-16）。

## 一句话

选一个**选题方案** + 可选**研究方案** + 可选**文献综述** + 手填进度 → 拼 7 章：
研究背景 / 文献综述 / 研究问题 / 研究方法 / 创新点 / 进度安排 / 参考文献。

**不调大模型**：所有文字都来自用户已有的材料（或自己填的进度）。缺哪章就在那章
写「待补充」并指明去哪补 —— 不空转、不编。

## 章节与来源（唯一的「口径表」，改这里就改全站）

| key | 章标题 | 来源 | 缺失提示（hint） |
|---|---|---|---|
| background | 研究背景 | `topic_plan.summary` + `dimensions` 三维 | 去 构思→选题 生成 |
| review | 文献综述 | `review.content.sections` | 去 写作→综述 生成 |
| question | 研究问题 | `idea.problem` | 去 构思→方案 生成/选一个 |
| method | 研究方法 | `idea.method` | 同上 |
| innovation | 创新点 | `idea.innovation` | 同上 |
| schedule | 进度安排 | `schedule_text`（用户填） | 自己按季度写 |

第 7 章「参考文献」不入 `sections`：它是 `references` 数组（编号 + 条目），
前端与 docx 各自渲染。

## 引用重编号

综述正文里的 `[K1]` 是综述自己的登记号。这里用 `review_export.citation_numbering`
把它换成**与本文参考文献列表一致的 `[n]`**：

1. 参考文献顺序 = 综述 citations（按 `citation_numbering` 的正文出现顺序）→
   选题方案 evidence → 研究方案 related_docs（去重，后者只补新文献）；
2. `document_id → n` 映射建好后，把综述正文里的 `[K]` 逐个换成 `[n]`。

**排在前面的综述文献编号连续（1..m），追加的文献接在后面** —— 与
`citation_numbering` 的编号严格一致（它按正文出现顺序从 1 开始）。
未在 citations 里登记的 `K` 键保留原样（同 `renumber_citations` 的口径）。

## 参考文献条目

复用 `citation_format.format_references(docs, "gbt7714")`：`[1] 作者. 题名[J]. 刊名, 年…`。
它自带 `[n]` 前缀 —— 所以 `references[i].text` **含编号**，前端直接逐行显示即可。
只有一个例外：查不到的文献（已删除）会被跳过，编号由 `format_references` 按剩余顺序重排，
所以正文的 `[n]` 映射必须按「最后留下的 docs 顺序」来建（见 `_assemble`）。
"""

from __future__ import annotations

import io
import logging
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.document import Document
from app.models.idea import Idea
from app.models.proposal import (
    SECTION_MISSING,
    SECTION_OK,
    ProposalReport,
    new_section,
)
from app.models.research import TopicPlan
from app.models.review import Review
from app.models.user import User, UserRole, utcnow
from app.services import citation_format, ideas as ideas_service, library
from app.services import review_export

logger = logging.getLogger(__name__)

#: 6 个正文章（第 7 章「参考文献」走 references）。顺序即章序。
SECTION_KEYS: tuple[tuple[str, str], ...] = (
    ("background", "研究背景"),
    ("review", "文献综述"),
    ("question", "研究问题"),
    ("method", "研究方法"),
    ("innovation", "创新点"),
    ("schedule", "进度安排"),
)

#: 进度安排为空时的章内占位文本（docx 与页面共用同一句，避免两处措辞不同）
SCHEDULE_PLACEHOLDER = "（待补充：按你的实际节奏写，例如「第 1 学期：完成数据收集与文献综述；第 2 学期：模型构建与实证；第 3 学期：论文撰写与投稿」）"

#: 「研究背景」三维度的中文小标题
_DIMENSION_LABELS = (("policy", "政策背景"), ("market", "市场背景"), ("pain_point", "痛点"))

#: 文献综述缺失 / 空内容 / 未选综述的提示（写死在代码里，前端与导出同文）
_HINT_REVIEW_NONE = "还没有选综述。去「写作 → 综述」生成一份（选文献 → 生成综述），再回来重新组装。"
_HINT_REVIEW_EMPTY = "这份综述没有正文（可能生成失败）。换一份综述，或去「写作 → 综述」重新生成。"
_HINT_IDEA_NONE = "还没有选研究方案。去「构思 → 方案」生成或选一个研究方案，再回来重新组装。"
_HINT_IDEA_EMPTY = "这份研究方案里没有这一项。去「构思 → 方案」把 {field} 补上，再回来重新组装。"
_HINT_BACKGROUND = "这个选题方案没有摘要与三维度分析。去「构思 → 选题」重新生成一个方案（或换一个）。"
_HINT_SCHEDULE = "进度安排需要你自己写 —— 系统里没有你的时间安排数据。点这里填「进度安排」，或导出后在 Word 里补。"


# ---------------------------------------------------------------------------
# 取数（可见性口径同各自模块）
# ---------------------------------------------------------------------------


def _get_topic_plan(db: Session, user: User, plan_id: str) -> TopicPlan:
    try:
        key = uuid.UUID(str(plan_id))
    except (ValueError, AttributeError):
        raise ApiError(404, "TOPIC_PLAN_NOT_FOUND", "选题方案不存在或您无权访问") from None
    plan = db.get(TopicPlan, key)
    if plan is None:
        raise ApiError(404, "TOPIC_PLAN_NOT_FOUND", "选题方案不存在或您无权访问")
    if plan.owner_id != user.id and user.role != UserRole.admin.value:
        raise ApiError(404, "TOPIC_PLAN_NOT_FOUND", "选题方案不存在或您无权访问")
    return plan


def _get_idea(db: Session, user: User, idea_id: str) -> Idea:
    try:
        key = uuid.UUID(str(idea_id))
    except (ValueError, AttributeError):
        raise ApiError(404, "IDEA_NOT_FOUND", "研究方案不存在或您无权访问") from None
    idea = db.get(Idea, key)
    if idea is None or not ideas_service.is_visible(user, idea):
        raise ApiError(404, "IDEA_NOT_FOUND", "研究方案不存在或您无权访问")
    return idea


def _get_review(db: Session, user: User, review_id: str) -> Review:
    try:
        key = uuid.UUID(str(review_id))
    except (ValueError, AttributeError):
        raise ApiError(404, "REVIEW_NOT_FOUND", "综述不存在或您无权访问") from None
    review = db.get(Review, key)
    if review is None or (review.owner_id != user.id and user.role != UserRole.admin.value):
        raise ApiError(404, "REVIEW_NOT_FOUND", "综述不存在或您无权访问")
    return review


# ---------------------------------------------------------------------------
# 各章组装
# ---------------------------------------------------------------------------


def _clean(text: Any) -> str:
    return str(text or "").strip()


def _norm_uuid(raw: Any) -> str:
    """规范化成 str(uuid)（小写带连字符）；不是合法 uuid → 空串。"""
    try:
        return str(uuid.UUID(str(raw)))
    except (ValueError, AttributeError, TypeError):
        return ""


def _background_section(plan: TopicPlan) -> dict[str, Any]:
    """研究背景：summary + 三维度（政策 / 市场 / 痛点）。每段前带小标题。"""
    blocks: list[str] = []
    summary = _clean(plan.summary)
    if summary:
        blocks.append(summary)
    dimensions = plan.dimensions if isinstance(plan.dimensions, dict) else {}
    for key, label in _DIMENSION_LABELS:
        item = dimensions.get(key)
        text = ""
        if isinstance(item, dict):
            text = _clean(item.get("text"))
        elif isinstance(item, str):
            text = _clean(item)
        if text:
            blocks.append(f"【{label}】{text}")
    if not blocks:
        return new_section(
            key="background", heading="研究背景", status=SECTION_MISSING, hint=_HINT_BACKGROUND
        )
    return new_section(key="background", heading="研究背景", content="\n\n".join(blocks))


def _review_section(
    review: Review | None,
) -> tuple[dict[str, Any], dict[str, str], list[str], dict[str, dict[str, Any]]]:
    """文献综述章 + (K 键 → document_id) + 引用的 document_id 顺序 + citation 元数据快照。

    `citation_meta`：`document_id → {title, authors, year, venue}`。
    演示库里有些综述的 citations 指向的文献已不在 `documents` 表（旧快照）——
    这时用 citation 自带的作者 / 年份 / 刊名拼 GB/T 7714 条目，不因为查不到就丢文献。
    """
    if review is None:
        return (
            new_section(key="review", heading="文献综述", status=SECTION_MISSING, hint=_HINT_REVIEW_NONE),
            {},
            [],
            {},
        )
    content = review.content if isinstance(review.content, dict) else {}
    sections = content.get("sections")
    parts: list[str] = []
    if isinstance(sections, list):
        for item in sections:
            if not isinstance(item, dict):
                continue
            heading = _clean(item.get("heading"))
            body = _clean(item.get("content"))
            if body == "":
                continue
            parts.append(f"【{heading}】\n{body}" if heading else body)
    if not parts:
        return (
            new_section(key="review", heading="文献综述", status=SECTION_MISSING, hint=_HINT_REVIEW_EMPTY),
            {},
            [],
            {},
        )

    # K 键 → document_id（citations），以及按正文出现顺序的 key 列表
    key_to_doc: dict[str, str] = {}
    citation_meta: dict[str, dict[str, Any]] = {}
    used_doc_ids: list[str] = []
    citations = content.get("citations")
    if isinstance(citations, list):
        for item in citations:
            if not isinstance(item, dict):
                continue
            key = review_export.normalize_citation_key(item.get("key"))
            doc_id = _norm_uuid(item.get("document_id"))
            if doc_id and doc_id not in citation_meta:
                citation_meta[doc_id] = {
                    "title": _clean(item.get("document_title")),
                    "authors": list(item.get("authors") or []),
                    "year": item.get("year"),
                    "venue": _clean(item.get("venue")),
                }
            if key and doc_id and key not in key_to_doc:
                key_to_doc[key] = doc_id
    numbering = review_export.citation_numbering(content)  # K → "1".."n"（正文出现顺序）
    ordered_keys = sorted(numbering, key=lambda k: int(numbering[k]))
    for key in ordered_keys:
        doc_id = key_to_doc.get(key)
        if doc_id and doc_id not in used_doc_ids:
            used_doc_ids.append(doc_id)

    body_text = "\n\n".join(parts)
    return (
        new_section(key="review", heading="文献综述", content=body_text),
        key_to_doc,
        used_doc_ids,
        citation_meta,
    )


def _idea_field_section(idea: Idea | None, *, field: str, key: str, heading: str) -> dict[str, Any]:
    if idea is None:
        return new_section(key=key, heading=heading, status=SECTION_MISSING, hint=_HINT_IDEA_NONE)
    text = _clean(getattr(idea, field, None))
    if text == "":
        labels = {"problem": "研究问题", "method": "研究方法", "innovation": "创新点"}
        return new_section(
            key=key,
            heading=heading,
            status=SECTION_MISSING,
            hint=_HINT_IDEA_EMPTY.format(field=labels.get(field, field)),
        )
    return new_section(key=key, heading=heading, content=text)


def _schedule_section(schedule_text: str | None) -> dict[str, Any]:
    body = _clean(schedule_text)
    if body == "":
        return new_section(
            key="schedule",
            heading="进度安排",
            status=SECTION_MISSING,
            hint=_HINT_SCHEDULE,
            content=SCHEDULE_PLACEHOLDER,
        )
    return new_section(key="schedule", heading="进度安排", content=body)


# ---------------------------------------------------------------------------
# 参考文献
# ---------------------------------------------------------------------------


def _evidence_doc_ids(plan: TopicPlan) -> list[str]:
    result: list[str] = []
    for item in plan.evidence or []:
        if isinstance(item, dict):
            doc_id = _clean(item.get("document_id"))
            if doc_id and doc_id not in result:
                result.append(doc_id)
    return result


#: 相邻同号引用（`[1][1]` / `[1] [1]`）→ 合成一个。
#: 成因：idea 正文里 K1 与 K5 是两个 chunk 的键但指向同一篇文献，重编号后同号相邻。
_ADJACENT_SAME_RE = re.compile(r"(\[\d+\])(\s*\1)+")


def _collapse_adjacent_markers(text: str) -> str:
    """`[1][1]` → `[1]`（只合并**相邻且同号**的；`[1][2]` 不动）。"""
    if not text:
        return text
    return _ADJACENT_SAME_RE.sub(r"\1", text)


def _idea_citations(idea: Idea | None) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """研究方案的引用映射：`citation_key → document_id` + 元数据快照（同 review 的 citation_meta）。"""
    key_to_doc: dict[str, str] = {}
    meta: dict[str, dict[str, Any]] = {}
    if idea is None:
        return key_to_doc, meta
    for item in idea.related_docs or []:
        if not isinstance(item, dict):
            continue
        doc_id = _norm_uuid(item.get("document_id"))
        key = review_export.normalize_citation_key(item.get("citation_key"))
        if doc_id and doc_id not in meta:
            meta[doc_id] = {
                "title": _clean(item.get("document_title")),
                "authors": list(item.get("authors") or []),
                "year": item.get("year"),
                "venue": _clean(item.get("venue")),
            }
        if key and doc_id and key not in key_to_doc:
            key_to_doc[key] = doc_id
    return key_to_doc, meta


def _idea_doc_ids(idea: Idea | None) -> list[str]:
    if idea is None:
        return []
    result: list[str] = []
    for item in idea.related_docs or []:
        if isinstance(item, dict):
            doc_id = _clean(item.get("document_id"))
            if doc_id and doc_id not in result:
                result.append(doc_id)
    return result


class _CitationStub:
    """citation 快照的鸭子类型（`citation_format._gbt7714` 只读这几个属性）。

    用途：演示库里有几份综述的 citations 指向的文献已不在 `documents` 表 ——
    这时用 citation 自带的作者 / 年份 / 刊名拼条目，而不是把这段引用丢成空号。
    """

    def __init__(self, *, title: str, authors: list[str], year: Any, venue: str):
        self.title = title
        self.authors = authors
        self.year = year
        self.venue = venue
        self.source_type = "manual"  # → [J]
        self.doi = None
        self.volume = None
        self.issue = None
        self.pages = None


def _resolve_references(
    db: Session, user: User, doc_ids: list[str], citation_meta: dict[str, dict[str, Any]]
) -> list[tuple[str, Any]]:
    """按顺序取『可格式化的文献对象』：`document_id → Document 或 citation 快照`。

    查不到文档（已删 / 旧快照）且没有 citation 元数据 → 跳过（不编条目）。
    """
    # 2026-12-21（全面检查 P3-8）：先把规范化后的 id 去重，再一次 in_() 取回
    # （原来是逐个 db.get(Document) + library.get_visible 又一次 db.get）。
    keys: list[tuple[str, uuid.UUID]] = []
    seen: set[str] = set()
    for raw in doc_ids:
        key_text = _norm_uuid(raw)
        if key_text == "" or key_text in seen:
            continue
        seen.add(key_text)
        keys.append((key_text, uuid.UUID(key_text)))
    docs_by_id: dict[uuid.UUID, Document] = {}
    if keys:
        docs_by_id = {
            doc.id: doc
            for doc in db.scalars(
                select(Document).where(Document.id.in_([key for _, key in keys]))
            ).all()
        }

    result: list[tuple[str, Any]] = []
    for key_text, key in keys:
        doc = docs_by_id.get(key)
        if doc is not None:
            # 可见性口径仍用 library.is_visible（与 get_visible 的判定同一份），
            # 不可见按原逻辑跳过 —— 不再多一次 db.get。
            if not library.is_visible(user, doc):
                continue
            result.append((key_text, doc))
            continue
        meta = citation_meta.get(key_text)
        if meta and _clean(meta.get("title")):
            result.append(
                (
                    key_text,
                    _CitationStub(
                        title=_clean(meta.get("title")),
                        authors=list(meta.get("authors") or []),
                        year=meta.get("year"),
                        venue=_clean(meta.get("venue")),
                    ),
                )
            )
    return result


# ---------------------------------------------------------------------------
# 组装入口
# ---------------------------------------------------------------------------


def _assemble(
    db: Session, user: User, plan: TopicPlan, idea: Idea | None, review: Review | None,
    schedule_text: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 (sections, references)。"""
    review_chapter, key_to_doc, review_doc_ids, citation_meta = _review_section(review)
    idea_key_to_doc, idea_meta = _idea_citations(idea)
    # 同一 document_id 两边都有时，综述的元数据优先（它本来是给综述写的）
    for doc_id, meta in idea_meta.items():
        citation_meta.setdefault(doc_id, meta)

    # 参考文献顺序：综述（按正文出现顺序）→ 选题方案 evidence → 研究方案 related_docs
    ordered_ids: list[str] = []
    for doc_id in [*review_doc_ids, *_evidence_doc_ids(plan), *_idea_doc_ids(idea)]:
        normalized = _norm_uuid(doc_id)
        if normalized and normalized not in ordered_ids:
            ordered_ids.append(normalized)

    items = _resolve_references(db, user, ordered_ids, citation_meta)
    docs = [doc for _, doc in items]
    # 最终编号 = items 位置 + 1（format_references 就是这么编的）；查不到的文献被跳过，
    # 所以编号必须按**留下来的 items** 重建 —— 不然正文 [n] 会与列表对不上
    doc_number = {doc_id: index + 1 for index, (doc_id, _doc) in enumerate(items)}

    # 综述正文的 [K] → [n]（K → document_id → n）
    if review is not None and review_chapter["status"] == SECTION_OK:
        k_to_number = {
            key: str(doc_number[doc_id])
            for key, doc_id in key_to_doc.items()
            if doc_id in doc_number
        }
        review_chapter["content"] = _collapse_adjacent_markers(
            review_export.renumber_citations(review_chapter["content"], k_to_number)
        )

    sections: list[dict[str, Any]] = [
        _background_section(plan),
        review_chapter,
        _idea_field_section(idea, field="problem", key="question", heading="研究问题"),
        _idea_field_section(idea, field="method", key="method", heading="研究方法"),
        _idea_field_section(idea, field="innovation", key="innovation", heading="创新点"),
        _schedule_section(schedule_text),
    ]

    # 研究方案三章里的 [K] 也要重编号（它自己的 K 是 idea.related_docs 的键，
    # 与综述的 K 是两套编号 —— 各用各的映射，别混）
    if idea_key_to_doc:
        idea_numbering = {
            key: str(doc_number[doc_id])
            for key, doc_id in idea_key_to_doc.items()
            if doc_id in doc_number
        }
        if idea_numbering:
            for item in sections:
                if item["key"] in ("question", "method", "innovation") and item["status"] == SECTION_OK:
                    item["content"] = _collapse_adjacent_markers(
                        review_export.renumber_citations(item["content"], idea_numbering)
                    )

    references: list[dict[str, Any]] = []
    if docs:
        # format_references 自带 `[n]` 前缀 —— 逐行拆开存（一行一个引用）
        text = citation_format.format_references(docs, "gbt7714")
        lines = [line for line in text.split("\n") if line.strip()]
        for index, (doc_id, _doc) in enumerate(items):
            line = lines[index] if index < len(lines) else ""
            references.append({"document_id": doc_id, "text": line})

    return sections, references


def build_proposal(
    db: Session,
    *,
    owner: User,
    topic_plan_id: str,
    idea_id: str | None = None,
    review_id: str | None = None,
    schedule_text: str | None = None,
    title: str | None = None,
) -> ProposalReport:
    """组一份开题报告并存成快照。"""
    plan = _get_topic_plan(db, owner, topic_plan_id)
    idea = _get_idea(db, owner, idea_id) if idea_id else None
    review = _get_review(db, owner, review_id) if review_id else None

    sections, references = _assemble(db, owner, plan, idea, review, schedule_text)

    name = _clean(title) or f"开题报告：{plan.title}"
    report = ProposalReport(
        owner_id=owner.id,
        title=name[:300],
        topic_plan_id=str(plan.id),
        topic_plan_title=(plan.title or "")[:500],
        idea_id=str(idea.id) if idea is not None else None,
        idea_title=(idea.title or "")[:500] if idea is not None else None,
        review_id=str(review.id) if review is not None else None,
        review_title=(review.title or "")[:500] if review is not None else None,
        schedule_text=(schedule_text or "").strip() or None,
        sections=sections,
        references=references,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report


# ---------------------------------------------------------------------------
# 序列化 / 导出
# ---------------------------------------------------------------------------


def serialize(report: ProposalReport) -> dict[str, Any]:
    sections = list(report.sections or [])
    references = list(report.references or [])
    missing = sum(1 for item in sections if item.get("status") == SECTION_MISSING)
    return {
        "id": str(report.id),
        "title": report.title,
        "topic_plan_id": report.topic_plan_id,
        "topic_plan_title": report.topic_plan_title,
        "idea_id": report.idea_id,
        "idea_title": report.idea_title,
        "review_id": report.review_id,
        "review_title": report.review_title,
        "schedule_text": report.schedule_text or "",
        "sections": sections,
        "references": references,
        "section_count": len(sections),
        "missing_count": missing,
        "reference_count": len(references),
        "created_at": report.created_at,
        "updated_at": report.updated_at,
    }


def summary_of(report: ProposalReport) -> dict[str, Any]:
    sections = list(report.sections or [])
    return {
        "id": str(report.id),
        "title": report.title,
        "topic_plan_title": report.topic_plan_title,
        "missing_count": sum(1 for item in sections if item.get("status") == SECTION_MISSING),
        "reference_count": len(report.references or []),
        "created_at": report.created_at,
        "updated_at": report.updated_at,
    }


def _docx_set_east_asian(style, font_name: str) -> None:
    from docx.oxml.ns import qn

    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), font_name)


def to_docx(report: ProposalReport) -> bytes:
    """导出 Word：标题 → 一行来源 → 6 章正文 → 参考文献（GB/T 7714 编号）。

    缺失的章不删：写一行「【待补充】{hint}」—— 一份明说自己缺什么的开题报告，
    比一份悄悄少一章的更诚实，用户也知道去哪里补。
    """
    from docx import Document as DocxDocument
    from docx.shared import Pt

    document = DocxDocument()
    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(10.5)
    _docx_set_east_asian(normal, "宋体")

    document.add_heading(str(report.title), level=0)
    sources = [f"选题方案：{report.topic_plan_title}"]
    if report.idea_title:
        sources.append(f"研究方案：{report.idea_title}")
    if report.review_title:
        sources.append(f"文献综述：{report.review_title}")
    document.add_paragraph("｜".join(sources))
    missing = sum(
        1 for item in (report.sections or []) if isinstance(item, dict) and item.get("status") == SECTION_MISSING
    )
    meta = f"共 {len(report.sections or [])} 章 + 参考文献 {len(report.references or [])} 条"
    if missing > 0:
        # 没有任何缺章时不说这句（否则一句说明文字会让「有没有缺章」的判据失真）
        meta += f"；其中 {missing} 章为「【待补充】」（还没有来源材料）"
    document.add_paragraph(meta)

    for item in report.sections or []:
        if not isinstance(item, dict):
            continue
        heading = str(item.get("heading") or "")
        document.add_heading(heading, level=1)
        if item.get("status") == SECTION_MISSING:
            hint = str(item.get("hint") or "")
            placeholder = str(item.get("content") or "").strip()
            document.add_paragraph(f"【待补充】{hint}")
            if placeholder and placeholder != hint:
                document.add_paragraph(placeholder)
            continue
        body = str(item.get("content") or "")
        for block in body.split("\n\n"):
            text = block.strip()
            if text:
                document.add_paragraph(text)

    document.add_heading("参考文献", level=1)
    references = report.references or []
    if references:
        for item in references:
            if isinstance(item, dict) and str(item.get("text") or "").strip():
                document.add_paragraph(str(item["text"]).strip())
    else:
        document.add_paragraph("（暂无参考文献：这份选题方案还没有关联文献）")

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
