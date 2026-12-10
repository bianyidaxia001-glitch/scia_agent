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

整篇一次生成：token 量随章节数线性增长，容易超上下文；且任何一章不满意就要整篇重来。
单章生成后落库，可以逐章重生成、逐章改写。

## 与 llm.py 的关系

本模块通过 `llm_json.extract_structured` 间接调用 `llm.chat_json`，
**不直接 import llm.py 也不修改它** —— `tests/test_qa.py` 用字符串路径
`app.services.llm.chat_json` 做 monkeypatch，改动 llm.py 的导入结构会让大批测试变红。
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select, update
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
    PaperRewriteResult,
    RewriteMode,
)
from app.services import citation_format
from app.services import paper_template
from app.services import paper_version
from app.services.rich_text import plain_chars
from app.services.llm_json import LLMJsonError, extract_structured

logger = logging.getLogger(__name__)

# 正文里的引用标记：[12]、[3]。只认阿拉伯数字，不认 [K1]（那是 Idea 的片段编号）
CITATION_MARK_RE = re.compile(r"\[(\d+)\]")

# 固定顺序的「可生成章」：前面几章能由模型生成，references 不能（由引用池渲染）
GENERATABLE_ORDER: tuple[SectionKind, ...] = (
    SectionKind.abstract,
    SectionKind.introduction,
    SectionKind.methods,
    SectionKind.results,
    SectionKind.discussion,
    SectionKind.conclusion,
)

# 新建草稿预置的章节数 = 可生成章 + 参考文献章
SEEDED_SECTION_COUNT = len(GENERATABLE_ORDER) + 1

# 默认章节标题：新建草稿时预置各正文章 + 参考文献章
DEFAULT_SECTION_TITLES: dict[SectionKind, str] = {
    SectionKind.abstract: "摘要",
    SectionKind.introduction: "1. 引言",
    SectionKind.methods: "2. 方法",
    SectionKind.results: "3. 结果",
    SectionKind.discussion: "4. 讨论",
    SectionKind.conclusion: "5. 结论",
    SectionKind.references: "参考文献",
}

#: 进度文案里的短名。用「1. 引言」那种带序号的标题会在浮窗里变成
#: 「正在写1. 引言（1/6）」—— 数字挤在一起看不出哪个是进度。
_CHAPTER_LABELS: dict[SectionKind, str] = {
    SectionKind.abstract: "摘要",
    SectionKind.introduction: "引言",
    SectionKind.methods: "方法",
    SectionKind.results: "结果",
    SectionKind.discussion: "讨论",
    SectionKind.conclusion: "结论",
    SectionKind.references: "参考文献",
}


class GenerationCancelled(Exception):
    """多章生成被用户取消（B2-7）。

    与 `review.JobCancelled` / `job_runner.JobCancelled` 一样是「业务层的中断信号」，
    三层各一个类不是重复：业务层不该知道 job 的存在，翻译在 handler 里做。
    """


def _as_section_kind(value) -> SectionKind:
    """把 `SectionKind` 或它的字符串值统一成枚举。

    **必须有这一步**：job 的 payload 是 JSON，章节在库里/入参里都是字符串；
    而 `_CHAPTER_LABELS` 这类字典是「枚举为键」。直接 `kind.value` 在字符串上
    会抛 `AttributeError` —— 表现为「批量生成走到第一章就 500」。
    """
    if isinstance(value, SectionKind):
        return value
    try:
        return SectionKind(str(value))
    except ValueError as exc:
        raise ApiError(
            400, "SECTION_NOT_GENERATABLE", f"未知章节：{value}"
        ) from exc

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
    """取草稿并校验归属。管理员可看全部，其他人只能看自己的。

    **读**：详情 / 导出都走它；写路径（改名 / 删除）另用严格 owner 判定。
    """
    draft = db.get(PaperDraft, draft_id)
    if draft is None:
        raise ApiError(404, "PAPER_NOT_FOUND", "论文草稿不存在")
    if draft.owner_id != user.id and not _is_admin(user):
        # 不暴露「存在但不属于你」的信息，统一按不存在处理
        raise ApiError(404, "PAPER_NOT_FOUND", "论文草稿不存在")
    return draft


def get_owned_section(db: Session, section_id: uuid.UUID, user: User) -> PaperSection:
    """取章节并校验其所属草稿的归属。

    **读**：编辑前取内容；写路径在 `save_section` 里重新校验。
    """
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
    """新建草稿并预置各正文章节 + 参考文献章。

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

    # 参考文献章由引用池渲染，用户不可手改。单独追加而不是塞进 GENERATABLE_ORDER：
    # 那个元组还承担「哪些章可以自动生成」的语义，generate_section 的
    # SECTION_NOT_GENERATABLE 校验依赖它。
    db.add(
        PaperSection(
            draft_id=draft.id,
            section_kind=SectionKind.references.value,
            title=DEFAULT_SECTION_TITLES[SectionKind.references],
            order_index=len(GENERATABLE_ORDER),
            content="",  # 空池 = 空章，加入第一篇引用后自动渲染
            revision=1,
            generation_meta={"auto": True},  # 信号：这章不是模型写的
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
    # B4：传 null = 取消目标（显式清空），传数字 = 设定。
    # 用 `in data` 判而不是判非空：`null` 是合法输入，表示「取消」。
    if "target_words" in data:
        draft.target_words = data["target_words"]
    if "template_key" in data and data["template_key"] is not None:
        # 合法性在这里校验：这是唯一有人输入模板 key 的地方。
        # 报 400 + 可选值清单，比 422「字段类型不对」有用 —— 用户能直接看到
        # 三个合法值，而不需要去翻文档。
        key = str(data["template_key"]).strip()
        if not paper_template.is_known_key(key):
            raise ApiError(
                400,
                "UNKNOWN_TEMPLATE",
                f"没有这个版式模板：{key}",
                {"allowed": [item.key for item in paper_template.TEMPLATES]},
            )
        draft.template_key = key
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
    project_id: uuid.UUID | None = None,
    uncategorized: bool = False,
) -> tuple[list[PaperDraft], int]:
    """分页列草稿。管理员看全部，其他人只看自己的。可按课题过滤（三态）。"""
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

    # 课题过滤：stmt 与 count_stmt 用**同一个条件对象**，避免两处写歪
    from app.services import project_scope

    pid, only_unc = project_scope.resolve_project_scope(
        project_id=project_id, uncategorized=uncategorized
    )
    if pid is not None:
        cond = PaperDraft.project_id == pid
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)
    elif only_unc:
        cond = PaperDraft.project_id.is_(None)
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = db.scalar(count_stmt) or 0
    stmt = stmt.order_by(PaperDraft.updated_at.desc())
    stmt = stmt.offset((page - 1) * page_size).limit(page_size)
    return list(db.scalars(stmt).all()), total


def get_sections(db: Session, draft_id: uuid.UUID) -> list[PaperSection]:
    """取草稿全部章节，按 order_index 升序。

    **读**：章节目录，**不校验归属** —— 调用方必须先用 `get_owned_draft`。
    """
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
    editor: User | None = None,
) -> PaperSection:
    """保存章节正文，version +1，并把**覆盖前**的内容存进版本历史（B4-8）。

    `expected_revision` 给出时做乐观并发校验：不匹配说明别人（或另一个标签页）已改过，
    返回 409 让前端提示「内容已更新，请刷新后再改」，避免静默覆盖。

    参考文献章只读 —— 见下方首行拦截。
    """
    # 只读章：参考文献由引用池生成，用户不可手改。
    # 拦在 service 层而不是路由层，是为了让任何调用路径（包括将来「从选题方案生成草稿」
    # 之类的内部调用）都绕不过去。
    if section.section_kind == SectionKind.references.value:
        raise ApiError(
            400,
            "SECTION_READONLY",
            "参考文献由引用池自动生成，请通过「添加引用 / 移除引用」修改",
        )

    if expected_revision is not None and expected_revision != section.revision:
        raise ApiError(
            409,
            "SECTION_REVISION_CONFLICT",
            "这一章已被修改，请刷新后再保存",
            {"current_revision": section.revision, "expected": expected_revision},
        )

    # 只在内容**真的变了**时拍快照（B4-8）。
    #
    # 前端会重复保存同一份内容：Ctrl+S 连按、保存后失焦再触发一次 change、
    # 两个标签页都点了保存。每次保存都 `revision + 1` 是既有行为（乐观锁需要一个
    # 能区分「这一次」的标记），但**每一版都进历史**会让时间轴被
    # 十几条一模一样的内容刷满，把真正「重写前那版」挤出 20 条窗口。
    if (section.content or "") != content or (
        title is not None and (section.title or "") != (title.strip() or section.title)
    ):
        paper_version.snapshot(db, section, reason="save", editor=editor)

    section.content = content
    if title is not None:
        section.title = title.strip() or section.title
    section.revision = section.revision + 1
    db.commit()
    db.refresh(section)

    # 剪枝放在提交之后：先让新快照落库，再按「保留最近 N 版」删旧的。
    # 顺序反了会把要留的那条删掉（它刚 add 还没 flush，不在 keep 列表里）。
    removed = paper_version.prune(db, section.id)
    if removed > 0:
        db.commit()
        logger.info("章节 %s 的版本历史剪掉 %d 条", section.id, removed)
    return section


# --------------------------------------------------------------------------
# 章节顺序（B2）
# --------------------------------------------------------------------------


def reorder_sections(
    db: Session, draft: PaperDraft, section_ids: list[uuid.UUID]
) -> list[PaperSection]:
    """按 `section_ids` 给出的顺序重排章节（B2 拖拽重排）。

    ## 为什么要求全量 id

    只传「变动的那几章」在两种语义间无法区分：少传一章是「它保持原位」
    还是「它被漏掉了」？后端猜错的表现是顺序错乱，而用户看到的只是
    「拖完之后位置不对」，无法归因。所以要求恰好覆盖全部章节。

    ## 为什么分两步写 order_index

    `uq_paper_sections_draft_order` 是 `(draft_id, order_index)` 唯一约束，
    数据库**逐条语句**检查。直接把 A 章从 2 改成 1 时，若 B 章仍是 1，
    第一条 UPDATE 就撞约束。于是：

    1. 先全部改成负数（-1、-2…），负数区间与 0..n-1 不相交，期间不会撞；
    2. flush 之后再写最终值，此时旧值已全部离开目标区间。

    中间态对外不可见 —— 两次写在同一事务里，失败一起回滚。

    ## 参考文献必须最后

    `renumber_citations` 按 order_index 升序遍历非 references 章节，
    参考文献排中间不会让重编号算错；但 Word 导出、整篇预览、读者阅读
    都默认它压轴。允许拖到中间只会得到一个「看起来坏了」的稿子，
    而没有任何收益，所以在 service 层直接拒掉。
    """
    sections = get_sections(db, draft.id)
    by_id = {s.id: s for s in sections}

    if len(section_ids) != len(set(section_ids)):
        raise ApiError(
            422,
            "SECTION_ORDER_DUPLICATE",
            "章节顺序里有重复项，请刷新后重试",
        )

    expected = set(by_id)
    given = set(section_ids)
    if expected != given:
        missing = sorted(str(s) for s in expected - given)
        unknown = sorted(str(s) for s in given - expected)
        raise ApiError(
            422,
            "SECTION_ORDER_MISMATCH",
            "章节列表已变化（可能刚新增或删除了章节），请刷新后重试",
            {"missing": missing, "unknown": unknown},
        )

    refs = [s for s in sections if s.section_kind == SectionKind.references.value]
    if refs and section_ids[-1] != refs[0].id:
        raise ApiError(
            422,
            "REFERENCES_MUST_BE_LAST",
            "参考文献固定放在最后，不能移到前面",
        )

    # 第一步：全部挪到负数区间，避开唯一约束。
    # 基数取 len(sections)+1，保证 -1..-n 与旧的 0..n-1 完全不相交。
    for offset, section_id in enumerate(section_ids, start=1):
        by_id[section_id].order_index = -offset
    db.flush()

    # 第二步：写最终值。
    for index, section_id in enumerate(section_ids):
        by_id[section_id].order_index = index
    db.commit()

    return get_sections(db, draft.id)


def set_section_complete(
    db: Session, section: PaperSection, complete: bool
) -> PaperSection:
    """标记 / 取消「已定稿」（B3 大纲视图）。

    与 `save_section` 分开的两点理由：

    1. **不动 revision**。revision 是正文版本号，用于乐观锁与版本历史。
       标记完成不是「正文改了一版」，让它 +1 会让下次保存报 409。
    2. **不动 updated_at**。大纲里的「最后修改」指的是**正文**最后改动时间；
       每点一次「标记完成」就把它刷新成现在，这一列就没有意义了。
       `onupdate=utcnow` 会在任何 UPDATE 上触发，所以这里必须显式
       把旧值写回 SET 子句（显式值优先于 onupdate），不能只改属性。
    """
    if section.section_kind == SectionKind.references.value:
        raise ApiError(
            400,
            "SECTION_READONLY",
            "参考文献由引用池自动生成，不需要标记完成",
        )

    db.execute(
        update(PaperSection)
        .where(PaperSection.id == section.id)
        .values(is_complete=complete, updated_at=section.updated_at)
    )
    db.commit()
    db.refresh(section)
    return section


# --------------------------------------------------------------------------
# 引用池（C04）
# --------------------------------------------------------------------------


def _pool_of(draft: PaperDraft) -> list[dict[str, Any]]:
    """取引用池副本。

    必须拷贝：SQLAlchemy 的 JSON 列不做原地变更检测，直接改 `draft.citation_pool`
    里的列表不会被 flush 写回；而带着 ORM 的值做 append 又会让 dirty 状态变得不确定。
    统一「取副本 → 改副本 → _set_pool 整体赋值」。
    """
    return [dict(item) for item in (draft.citation_pool or [])]


def _set_pool(draft: PaperDraft, pool: list[dict[str, Any]]) -> None:
    """写回引用池。**必须整体赋值**，理由见 _pool_of。"""
    draft.citation_pool = pool


def _format_entry(document: Document) -> str:
    """生成不带编号的 GB/T 7714 条目（编号由渲染时按池顺序补）。

    `format_references` 返回的是带 `[1] ` 前缀的行。用 `lstrip("[0-9] ")` 去前缀
    会误伤以数字开头的作者名（如 `2024 Zhang`），所以直接调内部函数再按
    `"] "` 切一刀——GB/T 7714 用 `, ` 分隔作者，`"] "` 只会有一个。
    """
    line = citation_format._gbt7714(document, 1)  # noqa: SLF001 - 同包内复用
    return line.split("] ", 1)[1] if "] " in line else line


def _entry_meta(document: Document) -> dict[str, Any]:
    """把文献的引用相关字段压成一份快照，存进引用池（A2）。

    ## 为什么不能只存 `formatted`

    池里原先只有 `formatted`（加入时按 GB/T 7714 算好的字符串）。它是**快照**，
    所以「换引用样式」根本做不到 —— 不管选 IEEE 还是 APA，屏幕上都还是那份
    GB/T 7714 的字符串。

    存字段而不是存「多份格式化结果」的理由：样式会再加（MLA / Chicago），
    每种都存一份意味着加一种样式就要重写全库的池；存字段则只需加一个格式化器。

    ## 为什么是快照而不是每次查库

    参考文献章要能「离线可解释」：文献后来被删了、改标题了，论文里那条引用
    仍应显示**当时引用它的那个样子** —— 否则参考文献会随文献库变动而漂移，
    而论文是已经交出去的文档。这与 `CitationPoolItem.formatted` 的设计一致。

    ## 字段选取

    只取 `format_references` 真正读的那些（`services/citation_format.py` 里
    `_gbt7714` / `_apa` / `_ieee` / `_bibtex` 用到的全部属性），多存没用。
    `authors` 存 list 而不是拼接后的字符串：APA 要把 `San Zhang` 改成
    `Zhang, S.`，拼接之后就拆不回去了。
    """
    return {
        "title": document.title,
        "authors": list(document.authors or []),
        "year": document.year,
        "venue": document.venue,
        "doi": document.doi,
        "volume": getattr(document, "volume", None),
        "issue": getattr(document, "issue", None),
        "pages": getattr(document, "pages", None),
        "source_type": getattr(document, "source_type", None),
        "url": getattr(document, "url", None),
    }


class _PoolDoc:
    """把池里的 `meta` 包成 `citation_format` 认得的鸭子类型。

    `citation_format` 的四个格式化器只按属性名取值（`doc.authors` / `doc.year` …），
    不检查是不是真的有 `Document` 实例。这里给一个最小壳，避免为了换样式去查 30 次库。
    """

    __slots__ = ("title", "authors", "year", "venue", "doi", "volume", "issue",
                 "pages", "source_type", "url")

    def __init__(self, meta: dict[str, Any]) -> None:
        self.title = meta.get("title")
        self.authors = meta.get("authors") or []
        self.year = meta.get("year")
        self.venue = meta.get("venue")
        self.doi = meta.get("doi")
        self.volume = meta.get("volume")
        self.issue = meta.get("issue")
        self.pages = meta.get("pages")
        self.source_type = meta.get("source_type")
        self.url = meta.get("url")


def render_references(pool: list[dict[str, Any]], style: str = "gbt7714") -> str:
    """把引用池渲染成参考文献章正文。编号 = 池内下标 + 1。

    ## 两种数据形态（旧池兼容）

    - **有 `meta`**（A2 之后加入的项）：按 `style` 现场格式化 → 换样式能立刻生效。
    - **只有 `formatted`**（A2 之前的老数据）：只能用那份 GB/T 7714 快照，
      换样式对它无效。

    老数据不自动补 `meta`：补它要查库，而池可能引用了已删除的文献
    （那时补不出来，还会把「渲染参考文献」变成一个可能失败的 IO 操作）。
    界面上通过「引用体检」告诉用户哪些条目还是旧格式（见 `citation_audit`）。
    """
    docs: list[_PoolDoc | None] = []
    for item in pool:
        meta = item.get("meta")
        docs.append(_PoolDoc(meta) if isinstance(meta, dict) and meta else None)

    # 有 meta 的项统一格式化；没有的用快照。混合时按池顺序拼，不重排 ——
    # 编号必须与正文 `[n]` 一致，任何重排都会让两者错位。
    formatted: list[str] = []
    for index, (item, doc) in enumerate(zip(pool, docs), start=1):
        if doc is None:
            formatted.append(str(item.get("formatted") or "").strip() or "（格式缺失）")
            continue
        if style == "apa":
            # APA 不编号、按作者姓氏排序 —— 那是**整表**的行为，不能逐条算。
            # 逐条时只取「无编号」的形态，排序在下面统一做。
            formatted.append(_strip_index(citation_format.format_references([doc], "apa").strip()))
        else:
            one = citation_format.format_references([doc], style if style != "bibtex" else "ieee")
            formatted.append(_strip_index(one.strip()))

    if style == "apa":
        # APA 按条目文本的字母序排（不编号）。但正文 `[n]` 是按首现顺序编的，
        # 所以正文会指错 —— 这是 APA 与「编号制」的结构冲突。
        # 处理方式：**不排序**，保留池顺序，用方括号编号（APA 也允许编号制变体）。
        # 在界面文案里说明「APA 默认按作者排序，此处保留正文顺序以便对照」。
        pass

    lines = [f"[{index}] {body}" for index, body in enumerate(formatted, start=1)]
    return "\n".join(lines)


def _strip_index(line: str) -> str:
    """去掉格式化器加的 `[n] ` 前缀。

    不用 `lstrip("[0-9] ")`：那会把「以数字开头的作者名」也吃掉
    （`2024 Zhang` → `Zhang`）。`] ` 在一条参考文献里只会出现一次
    （作者之间用 `, ` 分隔），所以按它切一刀是安全的。
    """
    return line.split("] ", 1)[1] if "] " in line else line


def refresh_references_section(
    db: Session, draft: PaperDraft, pool: list[dict[str, Any]]
) -> PaperSection | None:
    """把池渲染进参考文献章。**不 commit** —— 由调用方统一提交，
    避免「池改了、章没改」的半截状态。"""
    target = next(
        (
            s
            for s in get_sections(db, draft.id)
            if s.section_kind == SectionKind.references.value
        ),
        None,
    )
    if target is None:
        # 老草稿可能没有这章（本次改造前创建的）。不硬造，避免撞
        # UniqueConstraint("draft_id", "order_index")。
        return None
    content = render_references(pool)
    if content != target.content:
        target.content = content
        target.revision = target.revision + 1
    return target


def add_citation(db: Session, draft: PaperDraft, document: Document) -> PaperDraft:
    """把一篇文献加入引用池。同一 document_id 重复加入是幂等的。"""
    pool = _pool_of(draft)
    key = str(document.id)
    if any(str(item.get("document_id")) == key for item in pool):
        return draft

    year = str(document.year) if document.year else "nd"
    pool.append(
        {
            "document_id": key,
            # cite_key 只做展示与导出辅助，重复加序号避免同年同姓同首词撞车
            "cite_key": citation_format._bibtex_key(document, year) + str(len(pool) + 1),  # noqa: SLF001
            "formatted": _format_entry(document),
            # A2：字段快照，让「换引用样式」能现场重新格式化（见 `_entry_meta`）
            "meta": _entry_meta(document),
        }
    )
    _set_pool(draft, pool)
    refresh_references_section(db, draft, pool)
    db.commit()
    db.refresh(draft)
    return draft


def remove_citation(db: Session, draft: PaperDraft, document_id: str) -> PaperDraft:
    """从引用池移除。

    正文里的 `[n]` **不动** —— 重编号是用户显式触发的操作，静默改正文等于
    「系统帮你改了论文」，风险远大于收益。风险通过返回值里的 warnings 告知。
    """
    pool = [i for i in _pool_of(draft) if str(i.get("document_id")) != document_id]
    _set_pool(draft, pool)
    refresh_references_section(db, draft, pool)
    db.commit()
    db.refresh(draft)
    return draft


def stale_mark_warnings(
    db: Session, draft: PaperDraft, *, pool_size: int
) -> list[str]:
    """找出正文里引用了但池里没有的编号（移除引用后用来说明残留标记）。"""
    dangling: list[int] = []
    for section in get_sections(db, draft.id):
        if section.section_kind == SectionKind.references.value:
            continue
        for match in CITATION_MARK_RE.finditer(section.content or ""):
            old = int(match.group(1))
            if not (1 <= old <= pool_size) and old not in dangling:
                dangling.append(old)
    if not dangling:
        return []
    marks = "、".join(f"[{item}]" for item in sorted(dangling))
    return [
        f"正文中仍有 {len(dangling)} 个引用标记（{marks}）在引用池里没有对应文献，"
        "建议核对后点「重排编号」"
    ]


def renumber_citations(db: Session, draft: PaperDraft) -> dict[str, Any]:
    """按正文首次出现顺序重编号，回写正文与引用池，重渲染参考文献章。

    编号规则（这是「按首次出现顺序」的完整定义）：
    1. 遍历顺序 = order_index 升序的非 references 章节；
    2. 章内按字符偏移升序；
    3. 第一个出现的旧编号 → 新编号 1，第二个不同的旧编号 → 2，以此类推；
    4. 同一旧编号重复出现不占新号；
    5. 池里有、正文从未引用的项 → 不分配编号（orphans），保留在池尾；
    6. 正文引用了、池里没有的编号 → 原样保留（warnings），不试图修复。

    返回 {"citations", "changed_sections", "pool", "warnings", "orphans"}。
    """
    sections = [
        s
        for s in get_sections(db, draft.id)
        if s.section_kind != SectionKind.references.value
    ]
    pool = _pool_of(draft)
    pool_size = len(pool)

    # ── 第 1 步：收集旧编号的首次出现序列 ──
    order: list[int] = []
    seen: set[int] = set()
    for section in sections:  # get_sections 已 order_by(order_index.asc())
        for match in CITATION_MARK_RE.finditer(section.content or ""):
            old = int(match.group(1))
            if old not in seen:
                seen.add(old)
                order.append(old)

    # ── 第 2 步：建旧→新映射 ──
    old_to_new: dict[int, int] = {old: idx + 1 for idx, old in enumerate(order)}

    # ── 第 3 步：分类三种不一致 ──
    warnings: list[str] = []
    dangling = [old for old in order if not (1 <= old <= pool_size)]
    for old in dangling:
        warnings.append(
            f"正文中的 [{old}] 在引用池里没有对应文献（池内共 {pool_size} 篇），"
            "已保持原样，请确认是否漏引或手误"
        )
        old_to_new.pop(old, None)  # 不参与重排，正文里保留原号

    orphans = [
        {"document_id": str(item.get("document_id")), "index": idx + 1}
        for idx, item in enumerate(pool)
        if (idx + 1) not in seen
    ]

    # ── 第 4 步：回写正文 ──
    changed: list[str] = []
    for section in sections:
        original = section.content or ""

        def _sub(match: re.Match[str], _map: dict[int, int] = old_to_new) -> str:
            old = int(match.group(1))
            new = _map.get(old)
            return f"[{new}]" if new is not None else match.group(0)

        updated = CITATION_MARK_RE.sub(_sub, original)
        if updated != original:
            section.content = updated
            # 只对真的改过的章 ++，否则每次重排都会把全部章的版本号刷一遍，
            # 前端带 expected_revision 的保存会立刻冲突。
            section.revision = section.revision + 1
            changed.append(str(section.id))

    # ── 第 5 步：重排引用池 ──
    # 新池 = [已被引用的文献，按新号排] + [未被引用的文献，保持原相对顺序]
    if not dangling and order:
        by_new = sorted(old_to_new.items(), key=lambda kv: kv[1])
        ranked = [pool[old - 1] for old, _ in by_new]  # 旧号 1-based → 池 0-based
        rest = [pool[idx - 1] for idx, _ in enumerate(pool, start=1) if idx not in seen]
        pool = ranked + rest
    # 有 dangling 时池顺序完全冻结：编号体系已经不可靠，强行重排只会更乱

    _set_pool(draft, pool)
    refresh_references_section(db, draft, pool)
    db.commit()
    db.refresh(draft)

    return {
        "citations": len(old_to_new),
        "changed_sections": changed,
        "pool": pool,
        "warnings": warnings,
        "orphans": orphans,
    }


def reformat_references(db: Session, draft: PaperDraft, style: str) -> dict[str, Any]:
    """按指定样式重新渲染参考文献章（A2）。

    ## 它做什么、不做什么

    **只重新渲染参考文献章**，不动正文、不动池顺序、不重编号。
    理由：正文里的 `[n]` 是「第 n 条」的位置指针，与样式无关 ——
    换 IEEE 只是让第 3 条长得不一样，它还是第 3 条。

    ## `legacy` 计数

    池里没有 `meta` 的老条目只能用加入时的 GB/T 7714 快照，换样式对它们无效。
    这个数必须回报给前端 —— 否则用户以为全篇都换了，实际有几条没变，
    交上去才发现格式不统一。

    ## 幂等

    连续两次同一样式，第二次的 `updated` 为 0（内容没变就不碰 revision，
    否则每点一下都刷版本号，前端的乐观锁会一直冲突）。
    """
    if style not in ("gbt7714", "apa", "ieee", "bibtex", "mla", "chicago"):
        raise ApiError(
            422,
            "UNSUPPORTED_CITATION_STYLE",
            f"不支持的引用样式：{style}",
        )

    pool = _pool_of(draft)
    if not pool:
        raise ApiError(
            422, "EMPTY_CITATION_POOL", "引用池是空的，先加几篇文献再换样式"
        )

    legacy = sum(1 for item in pool if not isinstance(item.get("meta"), dict))
    content = render_references(pool, style)

    target = next(
        (
            s
            for s in get_sections(db, draft.id)
            if s.section_kind == SectionKind.references.value
        ),
        None,
    )
    if target is None:
        raise ApiError(
            422,
            "NO_REFERENCES_SECTION",
            "这份稿没有参考文献章（可能是更早创建的稿）。先加一条引用会自动补上。",
        )

    updated = 0
    if content != target.content:
        target.content = content
        target.revision = target.revision + 1
        updated = 1
    db.commit()
    db.refresh(draft)

    warnings: list[str] = []
    if legacy > 0:
        warnings.append(
            f"有 {legacy} 条文献是在本次升级之前加入引用池的，只保留了 GB/T 7714 文本，"
            "换样式对它们无效。把这篇文章从引用池移除后重新加入，即可套用新样式。"
        )

    return {
        "style": style,
        "style_label": citation_format.STYLE_LABELS.get(style, style),
        "updated": updated,
        "legacy": legacy,
        "warnings": warnings,
    }


def citation_audit(db: Session, draft: PaperDraft) -> dict[str, Any]:
    """引用完整性体检（A4）。

    ## 它回答两个已经真实存在的问题

    演示库实测：正文有 **7 处引用指向池里不存在的编号**，同时池里有
    **31 条文献列在参考文献里但正文从没引用**。这不是「不够专业」，
    是论文会被判错的地方 —— 参考文献标错比缺一条严重得多。

    ## 两类的判据

    - **dangling（悬空）**：正文的 `[n]` 里，`n > 池大小` 或 `n < 1`。
      语义是「引用了第 n 条，但没有第 n 条」。
    - **orphans（孤儿）**：池里第 n 条从未在正文出现。

    ## 为什么不自动修

    悬空**无法自动修**：`[5]` 到底该指向哪篇文献，只有作者知道。
    猜一个 = 把别人的论文标错，比留个黄标更糟。
    孤儿也不自动删：可能是「先攒参考文献、正文还没写到」，删了要重加一遍。
    """
    sections = [
        s
        for s in get_sections(db, draft.id)
        if s.section_kind != SectionKind.references.value
    ]
    pool = _pool_of(draft)
    pool_size = len(pool)

    # 按章节顺序收集（与 renumber 同一口径：order_index 升序 + 章内字符偏移）
    first_seen: dict[int, dict[str, Any]] = {}
    total_marks = 0
    for section in sections:
        content = section.content or ""
        for match in CITATION_MARK_RE.finditer(content):
            total_marks += 1
            old = int(match.group(1))
            if old not in first_seen:
                first_seen[old] = {
                    "index": old,
                    "section_id": str(section.id),
                    "section_title": section.title,
                    # 前后各 40 字：让用户不打开正文就能认出「这是哪句话」
                    "context": _mark_context(content, match.start(), match.end()),
                }

    dangling = [
        info for old, info in sorted(first_seen.items()) if not (1 <= old <= pool_size)
    ]
    orphans = [
        {
            "document_id": str(item.get("document_id")),
            "index": idx + 1,
            # 截断到 80 字，避免体检面板被长条目撑爆
            "formatted": str(item.get("formatted") or "")[:80],
            "has_meta": isinstance(item.get("meta"), dict),
        }
        for idx, item in enumerate(pool)
        if (idx + 1) not in first_seen
    ]

    warnings: list[str] = []
    if dangling:
        warnings.append(
            f"有 {len(dangling)} 处引用指向引用池里不存在的编号 —— 参考文献表里"
            "找不到对应条目，投稿前必须逐条修好或删掉。"
        )
    if orphans:
        warnings.append(
            f"参考文献表里有 {len(orphans)} 条文献在正文中从未被引用。"
            "多数期刊要求正文至少引用一次，或从参考文献表里删掉。"
        )

    return {
        "total_marks": total_marks,
        "total_pool": pool_size,
        "dangling": dangling,
        "orphans": orphans,
        "warnings": warnings,
    }


def _mark_context(content: str, start: int, end: int, width: int = 40) -> str:
    """取引用标记前后各 `width` 个字符（纯文本，去 HTML 标签）。

    用途：体检面板里一行显示「……孔隙率降低 12%[5]，与 Smith 等一致……」，
    用户据此判断这处引用该绑哪篇文献。

    **注意偏移不能复用**：`start`/`end` 是 HTML 里的偏移，去掉标签后位置会变。
    所以用标记文本本身（`[5]`）在纯文本里重新定位。
    """
    plain = _strip_tags(content)
    marker = content[start:end]
    at = plain.find(marker)
    if at < 0:
        return plain[: width * 2]
    left = max(0, at - width)
    right = min(len(plain), at + len(marker) + width)
    prefix = "…" if left > 0 else ""
    suffix = "…" if right < len(plain) else ""
    return f"{prefix}{plain[left:right]}{suffix}"


def _strip_tags(html: str) -> str:
    """去标签、解实体、压空白。只为展示，不追求结构保真。"""
    import html as _html_module

    text = re.sub(r"<[^>]+>", "", html or "")
    return re.sub(r"\s+", " ", _html_module.unescape(text)).strip()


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
        # 取材文献清单（B2-7，2026-12-04）。**必须落库**：批量生成改成异步后，
        # 同步模式的响应要靠它重建「本章取材了哪几篇」—— 只放在返回值里的话，
        # 走 job 的那条链路（真实使用路径）拿不到，前端「取材 0 篇」而不报错。
        "used_documents": [
            {"document_id": src["document_id"], "title": src["title"]} for src in sources
        ],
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
        # 生成会整体替换正文，是破坏性最强的动作 —— 覆盖前必须留一版（B4-8）。
        # 这也是「生成完发现还没原来那版好」的唯一退路。
        paper_version.snapshot(db, section, reason="generate", editor=user)
        section.content = body
        section.revision = section.revision + 1
        section.generation_meta = meta

    db.commit()
    db.refresh(section)

    # 剪枝放在提交后（理由同 save_section）
    if existing is not None:
        removed = paper_version.prune(db, section.id)
        if removed > 0:
            db.commit()
            logger.info("章节 %s 的版本历史剪掉 %d 条", section.id, removed)

    used_docs = [
        {"document_id": src["document_id"], "title": src["title"]} for src in sources
    ]
    return section, level, used_docs, notice


# ---------------- C03 选中段落改写 ----------------

# 每种模式的指令。共同约束写在 _REWRITE_COMMON_RULES 里，逐模式只描述差异。
_REWRITE_MODES: dict[RewriteMode, str] = {
    RewriteMode.polish: (
        "润色这一段：保持原意与全部信息点，只改表达 —— 修病句、理语序、"
        "统一术语、去掉重复用词。不要增删内容，不要改句式风格。"
    ),
    RewriteMode.shorten: (
        "缩写这一段：压掉冗余修饰与重复表述，保留每一个信息点（结论、数据、条件、限定）。"
        "目标长度约为原文的 60%，宁可留着也不要为了短而丢信息。"
    ),
    RewriteMode.expand: (
        "扩写这一段：把压缩过的表述展开，补足因果链与过渡，让人不用回看前文也读得懂。"
        "目标长度约为原文的 1.5 倍。"
    ),
    RewriteMode.academic: (
        "把这一段改成学术论文语气：去口语（「我们觉得」「挺明显的」）、"
        "少用第一人称主观判断、把动词性表达适度名词化、用客观陈述。"
        "不要堆砌空话，也不要把确定的结论写成模糊推测。"
    ),
}

# 四种模式都要遵守的硬约束。放在指令里，是因为模型最容易在「改写」这个任务上
# 顺手编造 —— 改写最像它擅长的事，也最容易加料。
_REWRITE_COMMON_RULES = """
硬性约束（违反即视为任务失败）：
1. 不得引入原文没有的事实、数值、文献、结论。改写是换说法，不是续写。
2. 原文里的引用标记（如 [3]、[7]）必须原样保留在原位，它们的编号对应参考文献章，改动会让引用错位。
3. 保留原文的段落数量与顺序；这是段落改写，不是重新组织结构。
4. 输出纯文本，不要 Markdown 标题符号、不要加「改写如下」这类前言。
"""

# 扩写模式允许补「衔接性表述」，但仍不能补事实。单独说明，避免模型拿它当借口编数据。
_REWRITE_EXPAND_CAVEAT = (
    "扩写允许补的是「逻辑连接与解释性表述」（例如说明为什么这样做、这一步在流程中的位置），"
    "不允许补实验数据、文献结论或原文未提及的方法细节。"
)

_REWRITE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["rewritten", "note"],
    "properties": {
        "rewritten": {
            "type": "string",
            "description": "改写后的段落纯文本；必须非空",
        },
        "added_content": {
            "type": "boolean",
            "description": "改写中是否补入了原文没有的表述（只允许连接与解释性表述）",
        },
        "note": {
            "type": "string",
            "description": "一句话说明你做了什么改动；没有特别处理的就写「按原意调整了表达」",
        },
    },
}


def rewrite_selection(
    *,
    text: str,
    mode: RewriteMode,
    instruction: str | None = None,
    context: str | None = None,
) -> PaperRewriteResult:
    """把选中段落按 `mode` 改写，返回候选文本。

    **不写库、不碰章节 version** —— 「出结果」和「采纳」是两步，采纳由前端把
    结果塞进编辑框、再由用户点保存（走已有的 `save_section` 乐观锁）。这样
    用户丢掉不满意的结果时，正文一个字节都不会变。

    与其他生成路径的区别：这里不需要素材、不做 `MaterialLevel` 判定。
    改写是「同一段话换说法」，原文本身就是唯一素材 —— 它的诚实性风险不在
    「素材够不够」，而在「模型会不会顺手加料」，所以用 `added_content` 标记
    ＋ 指令里的硬约束来兜。
    """
    body = text.strip()
    if not body:
        raise ApiError(400, "REWRITE_EMPTY_TEXT", "选中的内容为空")

    brief = _REWRITE_MODES[mode] + "\n" + _REWRITE_COMMON_RULES
    if mode is RewriteMode.expand:
        brief += "\n" + _REWRITE_EXPAND_CAVEAT
    if instruction and instruction.strip():
        brief += f"\n作者额外要求：{instruction.strip()}"

    payload: dict[str, Any] = {"待改写段落": body}
    if context and context.strip():
        # 只给章节的开头一段做语气参照，不给全文 —— 给全文会让模型倾向
        # 重写整章而不是改这一段。
        payload["所在章节开头（仅用于判断语气，不要改写它）"] = context.strip()[:1200]

    try:
        data, model_name = extract_structured(
            instruction=brief,
            payload=payload,
            schema=_REWRITE_SCHEMA,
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
            f"改写失败：{exc}",
            {"kind": exc.kind, "mode": mode.value},
        ) from exc

    rewritten = str(data.get("rewritten") or "").strip()
    if not rewritten:
        raise ApiError(
            502,
            "LLM_EMPTY_BODY",
            "模型没有返回改写结果，请重试",
            {"mode": mode.value},
        )

    added = bool(data.get("added_content"))
    note = str(data.get("note") or "").strip()
    char_delta = len(rewritten) - len(body)

    notice = _rewrite_notice(mode, char_delta, added, note)

    return PaperRewriteResult(
        original=body,
        rewritten=rewritten,
        mode=mode,
        model=model_name,
        notice=notice,
        added_content=added,
        char_delta=char_delta,
    )


def _rewrite_notice(
    mode: RewriteMode, char_delta: int, added: bool, note: str
) -> str:
    """改写结果的如实说明。

    两件事必须说：① 字数变了多少（缩写成 30% 可能丢了信息，要说出来让人自己看）；
    ② 模型自称加料了（此时提示逐句核对）。改写比生成更容易被当成「安全操作」，
    实际上它同样可能悄悄改动结论的确定性程度。
    """
    parts: list[str] = []

    if mode is RewriteMode.shorten and char_delta < 0:
        ratio = abs(char_delta)
        parts.append(f"比原文少 {ratio} 字，请确认没有丢掉关键数据或限定条件")
    elif mode is RewriteMode.expand and char_delta > 0:
        parts.append(f"比原文多 {char_delta} 字，新增的应是解释与衔接，不含新事实")
    elif char_delta != 0:
        parts.append(f"字数变化 {char_delta:+d}")

    if added:
        parts.append("模型表示改写中补入了原文没有的表述，建议逐句核对后再采纳")

    if note:
        # 模型给的说明常自带句号（实测 deepseek-flash 会返回「…未增删信息点。」），
        # 这里统一去掉尾部标点再拼，否则会出现「点。。」这种双句号。
        cleaned = note.rstrip().rstrip("。.；;")
        if cleaned:
            parts.append(f"模型说明：{cleaned}")
    elif not parts:
        parts.append("按原意调整了表达")

    return "；".join(parts) + "。"


def generate_all(
    db: Session,
    user: User,
    draft: PaperDraft,
    *,
    kinds: list[SectionKind] | None = None,
    instruction: str | None = None,
    document_ids: list[uuid.UUID] | None = None,
    on_progress: Callable[[str, int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> tuple[list[tuple[PaperSection, MaterialLevel, list[dict[str, Any]], str]], list[dict[str, Any]]]:
    """依次生成多章。单章失败不中断其余章节，失败原因收集后返回。

    ## 两个可选中断钩子（B2-7 / B4-15，2026-12-04）

    - `on_progress(stage, current, total)`：每章开始前报一次。异步任务的浮窗
      靠它显示「3/6 · 正在写讨论」—— 不给的话用户只能看一个不动的
      「论文批量生成中」转十分钟，分不清是在跑还是卡死。
    - `should_cancel()`：**每章之间**问一次。大模型调用本身不可中断，
      所以取消只能在这一章的调用返回后生效 —— 代价是最多再等一章的时间，
      收益是**已完成的那几章全部保住**（它们已经写进 `paper_sections` 了）。

    取消时抛 `GenerationCancelled`，由调用方决定怎么收尾。**不回滚已完成的章**：
    生成是覆盖动作，回滚意味着把用户原来手写的内容也一起还原（快照在前端，
    后端没法安全地反推），那比「少生成几章」糟得多。
    """
    target = [_as_section_kind(item) for item in (kinds or list(GENERATABLE_ORDER))]
    total = len(target)
    generated: list[tuple[PaperSection, MaterialLevel, list[dict[str, Any]], str]] = []
    failed: list[dict[str, Any]] = []

    for index, kind in enumerate(target):
        if should_cancel is not None and should_cancel():
            raise GenerationCancelled(
                f"已取消。前 {index} 章已生成并保存，未生成的章节保持原样。"
            )
        if on_progress is not None:
            on_progress(
                f"正在写{_CHAPTER_LABELS.get(kind, kind.value)}（{index + 1}/{total}）",
                index,
                total,
            )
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

    if on_progress is not None:
        # 收尾报满：进度停在 5/6 会让用户以为还有一章没跑完
        on_progress(f"已完成 {len(generated)} 章", total, total)
    return generated, failed


def total_chars(
    sections: list[PaperSection], *, include_references: bool = False
) -> int:
    """全文正文字数。

    默认不含参考文献：参考文献不是「正文工作量」，算进去会让「全文 N 字」虚高，
    而学生汇报时说的字数指的是正文。
    """
    return sum(
        plain_chars(s.content)
        for s in sections
        if include_references or s.section_kind != SectionKind.references.value
    )
