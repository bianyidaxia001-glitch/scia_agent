"""论文按章节生成的服务层（菜单 #9「论文撰写与修改」）。

## 核心约束：如实告知，不假装读到了全文

现有演示库的 86 篇文献、254 个分块**全部 `source='metadata'`**，
每块内容是「标题 + 作者 + 来源 + 年份 + 摘要 + 中文摘要 + 关键词」，
**没有正文、没有实验结果表格**，`documents.file_key` 全为空、`backend/storage/` 是空目录。

这意味着：
- 结构类章节（摘要、引言、讨论、结论）可以合理地基于摘要信息组织，标注 `abstract_only`；
- 数据类章节（方法、结果）**没有真实数据可依**，只能标注 `no_material` 并明确提示需人工补充实测数据。

绝不把模型编出来的数值写进「结果」章还谎称来自文献 —— 答辩时被追问数据出处会当场穿帮，
而且这属于伪造科研数据。因此生成结果里的 `notice` 字段必须如实写明依据与缺口。

## 为什么每章单独调一次模型

六章一次生成：token 量随章节数线性增长，容易超上下文；且任何一章不满意就要整篇重来。
单章生成后落库，可以逐章重生成、逐章改写。

## 与 llm.py 的关系

本模块通过 `llm_json.extract_structured` 间接调用 `llm.chat_json`，
**不直接 import llm.py 也不修改它** —— `tests/test_qa.py` 用字符串路径
`app.services.llm.chat_json` 做 monkeypatch，改动 llm.py 的导入结构会让大批测试变红。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.chunk import DocumentChunk
from app.models.document import Document, DocumentVisibility
from app.models.paper import PaperDraft, PaperSection, PaperStatus, SectionKind
from app.models.user import User, UserRole
from app.schemas.paper import (
    MaterialLevel,
    PaperDraftCreateRequest,
    PaperDraftUpdateRequest,
)
from app.services.llm_json import LLMJsonError, extract_structured

logger = logging.getLogger(__name__)

# 六章的固定顺序（references 不生成，由引用池渲染）
GENERATABLE_ORDER: tuple[SectionKind, ...] = (
    SectionKind.abstract,
    SectionKind.introduction,
    SectionKind.methods,
    SectionKind.results,
    SectionKind.discussion,
    SectionKind.conclusion,
)

# 默认章节标题：新建草稿时按六章预置
DEFAULT_SECTION_TITLES: dict[SectionKind, str] = {
    SectionKind.abstract: "摘要",
    SectionKind.introduction: "1. 引言",
    SectionKind.methods: "2. 方法",
    SectionKind.results: "3. 结果",
    SectionKind.discussion: "4. 讨论",
    SectionKind.conclusion: "5. 结论",
    SectionKind.references: "参考文献",
}

# 各章「有什么素材才敢写」：没有对应素材时降级为 no_material 并如实提示
_CHAPTER_NEEDS: dict[SectionKind, str] = {
    SectionKind.abstract: "文献标题、摘要与关键词",
    SectionKind.introduction: "研究背景方向的文献摘要",
    SectionKind.methods: "研究方法、工艺参数的具体描述",
    SectionKind.results: "实验实测数据或文献报告的数值结果",
    SectionKind.discussion: "可对比的文献结果与本研究的差异",
    SectionKind.conclusion: "前文已确定的主要发现",
}

# 各章的写作要求：直接写进 instruction，比让模型自由发挥稳定
_CHAPTER_BRIEF: dict[SectionKind, str] = {
    SectionKind.abstract: (
        "写这段论文摘要，200-300 字，包含研究目的、方法、主要发现、结论四层意思。"
        "只允许使用给定素材中确实出现的信息，不得添加素材里没有的数值。"
    ),
    SectionKind.introduction: (
        "写论文引言，600-900 字。按「研究背景 → 已有工作 → 存在的不足 → 本文要解决的问题」"
        "四段式组织。提到的已有工作必须来自给定素材，不得虚构文献作者或年份。"
    ),
    SectionKind.methods: (
        "写论文的方法章，500-800 字，描述研究方法与实验方案。"
        "**如果给定素材里没有具体的工艺参数、设备型号、试样制备流程，"
        "就只写方法的框架性描述，并在 missing 字段里列出需要作者补充的具体项。"
        "绝对不要编造参数数值。**"
    ),
    SectionKind.results: (
        "写论文的结果章。**只能陈述给定素材中明确出现的数值结果，并注明出自哪篇文献。**"
        "如果素材里没有任何可引用的数值，就把 body 写成对该如何组织结果分析的说明性文字，"
        "并让 has_measured_data 为 false、在 missing 里写「需作者补充本研究实测数据」。"
        "严禁虚构任何实验数据。"
    ),
    SectionKind.discussion: (
        "写论文的讨论章，500-800 字。分析结果的意义、与已有工作的异同、局限性。"
        "跨文献比较时只能使用素材中出现过的结论，不得编造对比数据。"
    ),
    SectionKind.conclusion: (
        "写论文的结论章，200-350 字。总结主要发现与贡献，指出后续工作方向。"
        "不要出现前文未提及的新结论。"
    ),
}

_CHAPTER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["body", "missing"],
    "properties": {
        "body": {
            "type": "string",
            "description": "章节正文（中文，纯文本，不要 Markdown 标题符号）",
        },
        "missing": {
            "type": "array",
            "items": {"type": "string"},
            "description": "作者需要自行补充的具体内容清单；没有缺口时为空数组",
        },
        "has_measured_data": {
            "type": "boolean",
            "description": "本章是否引用了素材中真实存在的数值结果；无数据时必须为 false",
        },
        "cited_documents": {
            "type": "array",
            "items": {"type": "string"},
            "description": "正文中实际引用到的文献标题，必须是给定素材里出现过的",
        },
    },
}


# --------------------------------------------------------------------------
# 权限
# --------------------------------------------------------------------------


def _is_admin(user: User) -> bool:
    """是否管理员。UserRole 只有 admin/member/guest 三档，没有 super_admin。"""
    return user.role == UserRole.admin


def get_owned_draft(db: Session, draft_id: uuid.UUID, user: User) -> PaperDraft:
    """取草稿并校验归属。管理员可看全部，其他人只能看自己的。"""
    draft = db.get(PaperDraft, draft_id)
    if draft is None:
        raise ApiError(404, "PAPER_NOT_FOUND", "论文草稿不存在")
    if draft.owner_id != user.id and not _is_admin(user):
        # 不暴露「存在但不属于你」的信息，统一按不存在处理
        raise ApiError(404, "PAPER_NOT_FOUND", "论文草稿不存在")
    return draft


def get_owned_section(db: Session, section_id: uuid.UUID, user: User) -> PaperSection:
    """取章节并校验其所属草稿的归属。"""
    section = db.get(PaperSection, section_id)
    if section is None:
        raise ApiError(404, "SECTION_NOT_FOUND", "章节不存在")
    draft = db.get(PaperDraft, section.draft_id)
    if draft is None:
        raise ApiError(404, "PAPER_NOT_FOUND", "论文草稿不存在")
    if draft.owner_id != user.id and not _is_admin(user):
        raise ApiError(404, "SECTION_NOT_FOUND", "章节不存在")
    return section


# --------------------------------------------------------------------------
# 草稿 CRUD
# --------------------------------------------------------------------------


def create_draft(
    db: Session, user: User, payload: PaperDraftCreateRequest
) -> PaperDraft:
    """新建草稿并预置六章空章节。

    预置而非按需创建：前端章节树一进来就有结构，用户不会面对一个空白页不知从哪下手；
    且「一键生成」不必再判断章节是否存在。
    """
    draft = PaperDraft(
        owner_id=user.id,
        title=payload.title.strip(),
        topic_plan_id=payload.topic_plan_id,
        target_venue=payload.target_venue,
        status=PaperStatus.drafting.value,
        citation_pool=[],
    )
    db.add(draft)
    db.flush()  # 拿到 draft.id

    for index, kind in enumerate(GENERATABLE_ORDER):
        db.add(
            PaperSection(
                draft_id=draft.id,
                section_kind=kind.value,
                title=DEFAULT_SECTION_TITLES[kind],
                order_index=index,
                content="",
                revision=1,
                generation_meta={},
            )
        )
    db.commit()
    db.refresh(draft)
    return draft


def update_draft(
    db: Session, draft: PaperDraft, payload: PaperDraftUpdateRequest
) -> PaperDraft:
    """改草稿元信息。只更新显式传入的字段，未传保持原值。"""
    data = payload.model_dump(exclude_unset=True)
    if "title" in data and data["title"] is not None:
        draft.title = data["title"].strip()
    if "status" in data and data["status"] is not None:
        draft.status = (
            data["status"].value
            if isinstance(data["status"], PaperStatus)
            else str(data["status"])
        )
    if "target_venue" in data:
        draft.target_venue = data["target_venue"]
    db.commit()
    db.refresh(draft)
    return draft


def delete_draft(db: Session, draft: PaperDraft) -> None:
    """删草稿。章节由外键 ondelete=CASCADE 一并删除（SQLite 需开 foreign_keys）。"""
    db.delete(draft)
    db.commit()


def list_drafts(
    db: Session,
    user: User,
    *,
    page: int = 1,
    page_size: int = 20,
    status: PaperStatus | None = None,
    keyword: str | None = None,
) -> tuple[list[PaperDraft], int]:
    """分页列草稿。管理员看全部，其他人只看自己的。"""
    stmt = select(PaperDraft)
    count_stmt = select(func.count()).select_from(PaperDraft)

    if not _is_admin(user):
        stmt = stmt.where(PaperDraft.owner_id == user.id)
        count_stmt = count_stmt.where(PaperDraft.owner_id == user.id)
    if status is not None:
        stmt = stmt.where(PaperDraft.status == status.value)
        count_stmt = count_stmt.where(PaperDraft.status == status.value)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(PaperDraft.title.ilike(like))
        count_stmt = count_stmt.where(PaperDraft.title.ilike(like))

    total = db.scalar(count_stmt) or 0
    stmt = stmt.order_by(PaperDraft.updated_at.desc())
    stmt = stmt.offset((page - 1) * page_size).limit(page_size)
    return list(db.scalars(stmt).all()), total


def get_sections(db: Session, draft_id: uuid.UUID) -> list[PaperSection]:
    """取草稿全部章节，按 order_index 升序。"""
    stmt = (
        select(PaperSection)
        .where(PaperSection.draft_id == draft_id)
        .order_by(PaperSection.order_index.asc())
    )
    return list(db.scalars(stmt).all())


# --------------------------------------------------------------------------
# 章节保存
# --------------------------------------------------------------------------


def save_section(
    db: Session,
    section: PaperSection,
    *,
    content: str,
    title: str | None = None,
    expected_revision: int | None = None,
) -> PaperSection:
    """保存章节正文，version +1。

    `expected_revision` 给出时做乐观并发校验：不匹配说明别人（或另一个标签页）已改过，
    返回 409 让前端提示「内容已更新，请刷新后再改」，避免静默覆盖。
    """
    if expected_revision is not None and expected_revision != section.revision:
        raise ApiError(
            409,
            "SECTION_REVISION_CONFLICT",
            "这一章已被修改，请刷新后再保存",
            {"current_revision": section.revision, "expected": expected_revision},
        )
    section.content = content
    if title is not None:
        section.title = title.strip() or section.title
    section.revision = section.revision + 1
    db.commit()
    db.refresh(section)
    return section


# --------------------------------------------------------------------------
# 素材收集
# --------------------------------------------------------------------------


def _load_source_chunks(
    db: Session,
    user: User,
    document_ids: list[uuid.UUID],
    max_documents: int,
) -> list[dict[str, Any]]:
    """取用于生成的文献素材分块。

    表名与列名按实测：分块表是 `document_chunks`，正文列是 `text`（不是 content）。
    只取 metadata 类分块（现有库里 254 个分块全部 source='metadata'），
    按文档聚合，最多 `max_documents` 篇。

    可见性：管理员取全部；其他用户取「自己的」或 `visibility` 为 team/public 的。
    这样既不会把别人的私有文献喂给模型，也不至于让普通用户拿不到公共库素材。
    """
    stmt = select(Document.id, Document.title).order_by(Document.created_at.desc())
    if document_ids:
        stmt = stmt.where(Document.id.in_(document_ids))
    if not _is_admin(user):
        stmt = stmt.where(
            or_(
                Document.owner_id == user.id,
                Document.visibility.in_(
                    [DocumentVisibility.team.value, DocumentVisibility.public.value]
                ),
            )
        )
    stmt = stmt.limit(max_documents)
    docs = db.execute(stmt).all()
    if not docs:
        return []

    doc_id_list = [row[0] for row in docs]
    chunk_stmt = (
        select(DocumentChunk)
        .where(DocumentChunk.document_id.in_(doc_id_list))
        .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
    )
    chunks = list(db.scalars(chunk_stmt).all())

    by_doc: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for chunk in chunks:
        by_doc.setdefault(chunk.document_id, []).append(
            {
                "chunk_id": str(chunk.id),
                "chunk_index": chunk.chunk_index,
                "content": chunk.text,
            }
        )

    out: list[dict[str, Any]] = []
    for doc_id, title in docs:
        out.append(
            {
                "document_id": str(doc_id),
                "title": title,
                "chunks": by_doc.get(doc_id, []),
            }
        )
    return out


def _build_material_text(sources: list[dict[str, Any]], char_budget: int = 6000) -> str:
    """把素材拼成交给模型的文本，控制总长度避免超上下文。"""
    parts: list[str] = []
    used = 0
    for index, src in enumerate(sources, start=1):
        body_parts: list[str] = []
        for chunk in src["chunks"]:
            text = (chunk.get("content") or "").strip()
            if text:
                body_parts.append(text)
        body = "\n".join(body_parts).strip()
        if not body:
            continue
        block = f"[文献 {index}] 标题：{src['title']}\n{body}"
        if used + len(block) > char_budget:
            remaining = char_budget - used
            if remaining > 200:
                parts.append(block[:remaining])
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)


def _material_level(sources: list[dict[str, Any]], kind: SectionKind) -> MaterialLevel:
    """判断这一章能拿到什么层次的素材。"""
    if not sources:
        return MaterialLevel.no_material
    has_any_text = any(
        (c.get("content") or "").strip() for src in sources for c in src["chunks"]
    )
    return MaterialLevel.abstract_only if has_any_text else MaterialLevel.no_material


def _notice_for(kind: SectionKind, level: MaterialLevel, missing: list[str]) -> str:
    """生成如实告知文案。前端直接显示在章节下方。"""
    need = _CHAPTER_NEEDS.get(kind, "相关信息")
    if level == MaterialLevel.no_material:
        base = (
            f"本章无可用素材（需要：{need}），内容为模型推演，"
            "不代表任何实测结果，请作者完整核实并补充。"
        )
    elif kind in (SectionKind.methods, SectionKind.results):
        base = (
            f"本章素材仅到摘要级（现有文献库未收录正文与实验数据），"
            f"文中数值请逐条核对原文；{need}需作者补充。"
        )
    else:
        base = "本章基于文献摘要级信息（标题/摘要/关键词）组织，未参考全文，引用处请核对原文。"
    if missing:
        base += " 待补：" + "；".join(missing[:6])
    return base


# --------------------------------------------------------------------------
# 生成
# --------------------------------------------------------------------------


def generate_section(
    db: Session,
    user: User,
    draft: PaperDraft,
    *,
    kind: SectionKind,
    instruction: str | None = None,
    document_ids: list[uuid.UUID] | None = None,
    max_documents: int = 8,
) -> tuple[PaperSection, MaterialLevel, list[dict[str, Any]], str]:
    """生成一章并落库。返回 (章节, 素材层次, 实际取材文献, 告知文案)。

    失败时抛 `ApiError`，不写入任何内容 —— 宁可让用户重试，也不落一段假内容。
    """
    if kind not in GENERATABLE_ORDER:
        raise ApiError(
            400,
            "SECTION_NOT_GENERATABLE",
            f"「{kind.value}」不支持自动生成",
            {"generatable": [k.value for k in GENERATABLE_ORDER]},
        )

    sources = _load_source_chunks(db, user, document_ids or [], max_documents)
    level = _material_level(sources, kind)
    material_text = _build_material_text(sources)

    if level == MaterialLevel.no_material:
        payload: str | dict[str, Any] = {
            "论文标题": draft.title,
            "目标期刊": draft.target_venue or "未指定",
            "素材": "（无可用文献素材）",
        }
    else:
        payload = {
            "论文标题": draft.title,
            "目标期刊": draft.target_venue or "未指定",
            "素材": material_text,
        }

    brief = _CHAPTER_BRIEF[kind]
    if instruction:
        brief += f"\n作者额外要求：{instruction.strip()}"

    try:
        data, model_name = extract_structured(
            instruction=brief,
            payload=payload,
            schema=_CHAPTER_SCHEMA,
            temperature=0.3,
        )
    except LLMJsonError as exc:
        status = {
            "not_configured": 503,
            "network": 504,
        }.get(exc.kind, 502)
        raise ApiError(
            status,
            f"LLM_{exc.kind.upper()}",
            f"章节生成失败：{exc}",
            {"kind": exc.kind},
        ) from exc

    body = str(data.get("body") or "").strip()
    missing_raw = data.get("missing") or []
    missing = [str(x).strip() for x in missing_raw if str(x).strip()] if isinstance(
        missing_raw, list
    ) else []
    has_measured = bool(data.get("has_measured_data"))

    if not body:
        raise ApiError(
            502,
            "LLM_EMPTY_BODY",
            "模型没有返回正文内容，请重试",
            {"section_kind": kind.value},
        )

    # 结果章声称有实测数据但素材层次只有摘要级 —— 不允许悄悄接受，如实降级
    notice = _notice_for(kind, level, missing)
    if kind is SectionKind.results and has_measured and level != MaterialLevel.no_material:
        notice += " 注意：本章引用的数值来自文献摘要，非本研究实测。"

    # 找到或新建该章节
    existing = None
    for sec in get_sections(db, draft.id):
        if sec.section_kind == kind.value:
            existing = sec
            break

    meta = {
        "model": model_name,
        "material_level": level.value,
        "prompt_hint": (instruction or "")[:500],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "notice": notice,
        "missing": missing[:20],
        "document_count": len(sources),
    }

    if existing is None:
        next_index = 0
        sections = get_sections(db, draft.id)
        if sections:
            next_index = max(s.order_index for s in sections) + 1
        section = PaperSection(
            draft_id=draft.id,
            section_kind=kind.value,
            title=DEFAULT_SECTION_TITLES.get(kind, kind.value),
            order_index=next_index,
            content=body,
            revision=1,
            generation_meta=meta,
        )
        db.add(section)
    else:
        section = existing
        section.content = body
        section.revision = section.revision + 1
        section.generation_meta = meta

    db.commit()
    db.refresh(section)

    used_docs = [
        {"document_id": src["document_id"], "title": src["title"]} for src in sources
    ]
    return section, level, used_docs, notice


def generate_all(
    db: Session,
    user: User,
    draft: PaperDraft,
    *,
    kinds: list[SectionKind] | None = None,
    instruction: str | None = None,
    document_ids: list[uuid.UUID] | None = None,
) -> tuple[list[tuple[PaperSection, MaterialLevel, list[dict[str, Any]], str]], list[dict[str, Any]]]:
    """依次生成多章。单章失败不中断其余章节，失败原因收集后返回。"""
    target = kinds or list(GENERATABLE_ORDER)
    generated: list[tuple[PaperSection, MaterialLevel, list[dict[str, Any]], str]] = []
    failed: list[dict[str, Any]] = []
    for kind in target:
        try:
            generated.append(
                generate_section(
                    db,
                    user,
                    draft,
                    kind=kind,
                    instruction=instruction,
                    document_ids=document_ids,
                )
            )
        except ApiError as exc:
            # 大模型未配置这类错误没必要继续试后面几章，直接整体抛出
            if exc.code == "LLM_NOT_CONFIGURED":
                raise
            failed.append({"section_kind": kind.value, "reason": exc.message})
            logger.warning("章节 %s 生成失败：%s", kind.value, exc.message)
    return generated, failed


def total_chars(sections: list[PaperSection]) -> int:
    """全文正文字数。"""
    return sum(len(s.content or "") for s in sections)
