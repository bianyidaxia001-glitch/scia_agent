"""全局搜索（C1）：一次查 9 类实体的标题。

## 这个模块存在的理由

26 个页面各搜各的。用户想找"我上个月建的那个选题方案"，得先想它在哪个菜单下 ——
而这件事他往往记不清，记得的是标题里的几个字。全局搜索要解决的只是这一步。

## 边界：**只搜标题 / 名称，不搜正文**

刻意不做全文检索。理由不是"做不了"（RAG 分块就在隔壁），是两种语义不能混：

- 这个面板回答「**那条记录在哪**」，按 Enter 要跳到页面；
- 正文检索回答「**哪篇文献提到了这个**」，结果是片段、不一定是某条记录。

混在一起，用户看到一条结果不知道点下去是跳转还是展开片段。
所以正文检索留在「联网检索」与「知识库」两页，各司其职。

## 可见性：一条都不在这里自己写

这是全局搜索最容易出事的地方 —— 它横跨 9 张表，每张表的可见性规则不同，
只要有一处写错（比如 copy 了 `owner_id == user.id` 而那个实体其实还有
"已发布的对会员可见"），搜索面板就成了越权读数据的入口。

所以 `_KINDS` 里每一类**必须**显式给出 `visibility`，没有默认值：

- 有现成 `visible_condition` 的（文献 / IDR / 关键词组）直接引用那个函数，
  与各自的列表接口用的是同一份代码；
- 其余 6 类是「本人 + admin 全部」，统一走 `_owner_or_admin`，
  与 `paper.py` / `experiment.py` 等列表接口的 `if not _is_admin(user)` 同构。

`visibility` 若是可选、有默认值，新加一类实体时忘了设就会静默泄露 ——
必填字段能让作者在写代码时被迫想一遍（而不是靠 reviewer 发现）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.experiment import ExperimentRecord
from app.models.idea import Idea
from app.models.note import DocumentNote
from app.models.paper import PaperDraft
from app.models.research import Achievement, TopicPlan
from app.models.review import Review
from app.models.search import KeywordGroup
from app.models.submission import SubmissionRecord
from app.models.user import User, UserRole
from app.services import ideas as ideas_service
from app.services import keyword_groups as keyword_service
from app.services import library as library_service
from app.services.text_search import escape_like

logger = logging.getLogger(__name__)

#: 每类实体最多返回几条。全局上限 = 9 × 5 = 45，够用户认出来，
#: 又不至于让面板变成第二个列表页。
PER_KIND = 5

#: 查询词最短长度。
#:
#: 单字搜索在这个库上的实际效果是"全部命中"（中文单字几乎出现在所有标题里），
#: 那不是搜索，是把面板变成一个随机列表。返回空 + 明确提示，比给一堆噪音好。
MIN_QUERY_LENGTH = 2


def _owner_or_admin(model) -> Callable[[User], object]:
    """「本人 + admin 全部」的可见性条件。

    与 `paper.py` / `experiment.py` / `achievement.py` / `submission.py` /
    `topics.py` 的列表接口同构（都是 `if not _is_admin(user): where(owner_id == user.id)`）。

    ## 为什么 admin 要看全部

    交付形态是"发压缩包给甲方"，对方第一次打开大概率用 admin 登录
    （README 第一个列的就是它）。不让 admin 看，演示时搜索面板是空的，
    等于交付了一个坏掉的功能。这与 `topics.py` 里那段注释是同一个判断。
    """

    def condition(user: User):
        if user.role == UserRole.admin.value:
            from sqlalchemy import true

            return true()
        return model.owner_id == user.id

    return condition


@dataclass(frozen=True)
class KindSpec:
    """一类可被搜到的实体。

    `visibility` 没有默认值 —— 见模块注释最后一段。
    """

    kind: str
    label: str
    model: object
    title_col: object
    visibility: Callable[[User], object]
    route: str
    #: 无 `updated_at` 的表用 `created_at` 排序
    order_col: object
    #: 补充信息（年份、期刊、所属文献…）。只放事实，不放状态中文。
    subtitle: Callable[[object], str]
    #: 状态 / 类别列。原始枚举值直接给前端，由 `constants/labels.ts` 翻译 ——
    #: 后端返回中文会形成"第二套状态措辞"，与前端 labels.ts 迟早漂移。
    status_col: object | None = None


def _year_venue(row: Document) -> str:
    parts: list[str] = []
    if row.year is not None:
        parts.append(str(row.year))
    if row.venue:
        parts.append(row.venue)
    return " · ".join(parts)


def _review_subtitle(row: Review) -> str:
    """综述的补充信息：可溯源率。

    这是「引用可溯源」硬约束的落地指标，也是用户判断「这条能不能直接用」的
    唯一依据。比重复一遍主题有用得多。
    """
    if row.traceable_rate is None:
        return ""
    return f"可溯源 {round(row.traceable_rate * 100)}%"


def _note_parent(row: DocumentNote) -> str:
    """摘录的补充信息：所属文献标题。

    没有这一条，搜索结果里出现一句正文片段、却不知道它摘自哪篇 ——
    用户还得再点进去看一眼才知道要不要点。
    """
    document = getattr(row, "_parent_title", None)
    return f"摘自《{document}》" if document else ""


#
# 顺序即「同分时的展示优先级」：越靠前越常用。
# 文献在前是因为"我库里有那篇论文吗"是最高频的一次查找。
#
_KINDS: tuple[KindSpec, ...] = (
    KindSpec(
        kind="document",
        label="文献",
        model=Document,
        title_col=Document.title,
        visibility=library_service.visible_condition,
        route="/library",
        order_col=Document.created_at,
        subtitle=_year_venue,
    ),
    KindSpec(
        # 综述（2026-12-04 补，B2-13 暴露的缺口）。
        #
        # 原来 9 类里**没有 reviews** —— 面板里输入「综述」只能搜到
        # 「RAG 检索与综述」这个**页面**，搜不到那 9 篇综述本身。
        # 而这正是用户最想找的东西（「上次那篇讲孔隙率的综述」）。
        #
        # 可见性与 `api/v1/reviews` 的 `_visible_condition` 一致：
        # 管理员看全部，其余只看本人。
        kind="review",
        label="综述",
        model=Review,
        title_col=Review.title,
        visibility=_owner_or_admin(Review),
        route="/reviews",
        order_col=Review.updated_at,
        # 副标题不用 `row.topic`：title 就是 `f"文献综述：{topic}"`，
        # 副标题是它的真前缀，100% 冗余，白占面板右侧一列（实测被截成
        # 「…对致密度与孔」，读不出任何新信息）。
        # 改成这页最值钱的指标：可溯源率。用户在面板里就能判断
        # 「这条能不能直接引用」。
        subtitle=_review_subtitle,
        status_col=Review.status,
    ),
    KindSpec(
        kind="idea",
        label="研究方案",
        model=Idea,
        title_col=Idea.title,
        visibility=ideas_service.visible_condition,
        route="/ideas",
        order_col=Idea.updated_at,
        subtitle=lambda row: "",
        status_col=Idea.status,
    ),
    KindSpec(
        kind="topic_plan",
        label="选题方案",
        model=TopicPlan,
        title_col=TopicPlan.title,
        visibility=_owner_or_admin(TopicPlan),
        route="/topics",
        order_col=TopicPlan.created_at,
        subtitle=lambda row: row.research_direction or "",
        status_col=TopicPlan.status,
    ),
    KindSpec(
        kind="experiment",
        label="实验记录",
        model=ExperimentRecord,
        title_col=ExperimentRecord.title,
        visibility=_owner_or_admin(ExperimentRecord),
        route="/experiments",
        order_col=ExperimentRecord.updated_at,
        subtitle=lambda row: "",
        status_col=ExperimentRecord.status,
    ),
    KindSpec(
        kind="paper",
        label="论文草稿",
        model=PaperDraft,
        title_col=PaperDraft.title,
        visibility=_owner_or_admin(PaperDraft),
        route="/papers",
        order_col=PaperDraft.updated_at,
        subtitle=lambda row: "",
        status_col=PaperDraft.status,
    ),
    KindSpec(
        kind="submission",
        label="投稿记录",
        model=SubmissionRecord,
        title_col=SubmissionRecord.paper_title,
        visibility=_owner_or_admin(SubmissionRecord),
        route="/submissions",
        order_col=SubmissionRecord.updated_at,
        subtitle=lambda row: row.venue or "",
        status_col=SubmissionRecord.status,
    ),
    KindSpec(
        kind="achievement",
        label="成果",
        model=Achievement,
        title_col=Achievement.title,
        visibility=_owner_or_admin(Achievement),
        route="/achievements",
        order_col=Achievement.updated_at,
        subtitle=lambda row: "",
        # 成果的 kind 是「论文 / 专利 / 软件著作权」，当类别显示
        status_col=Achievement.kind,
    ),
    KindSpec(
        kind="note",
        label="摘录",
        model=DocumentNote,
        title_col=DocumentNote.title,
        visibility=_owner_or_admin(DocumentNote),
        route="/library",
        order_col=DocumentNote.updated_at,
        subtitle=_note_parent,
    ),
    KindSpec(
        kind="keyword_group",
        label="关键词组",
        model=KeywordGroup,
        title_col=KeywordGroup.name,
        visibility=keyword_service.visible_condition,
        route="/search",
        order_col=KeywordGroup.updated_at,
        subtitle=lambda row: "",
    ),
)


def kind_labels() -> dict[str, str]:
    """`kind` → 中文名。给前端渲染分组标题用。

    由后端出而不是前端写死：加了新实体却忘了补前端映射时，
    界面会显示 `topic_plan` 这种原始 key —— 一眼就能看出漏了。
    """
    return {spec.kind: spec.label for spec in _KINDS}


# ---------------- 排序（纯函数，可单测） ----------------


def match_tier(title: str | None, query: str) -> int:
    """匹配档位：3 = 完全相同，2 = 前缀，1 = 包含，0 = 不匹配。

    ## 为什么用"档位"而不是打分公式

    打分公式（编辑距离、TF-IDF、BM25）在 9 类实体、每类 5 条的规模上
    只会制造解释成本 —— 用户看到结果顺序，想知道"为什么这条在前面"，
    而"标题完全一样 > 以它开头 > 只是包含"是他能自己验证的三种情况。

    ## 大小写与空白

    比较前都做 casefold + strip。用户输入 `lpbf` 时，标题 `LPBF 成形件…`
    应该是"前缀"而不是"包含" —— 否则这一档区分度就白设计了。
    """
    if not title:
        return 0
    needle = query.strip().casefold()
    haystack = title.strip().casefold()
    if not needle:
        return 0
    if haystack == needle:
        return 3
    if haystack.startswith(needle):
        return 2
    if needle in haystack:
        return 1
    return 0


def rank_hits(hits: list["Hit"], kind_order: dict[str, int]) -> list["Hit"]:
    """按「类别顺序 → 档位 → 标题」排序。

    ## 为什么类别在档位之前（2026-11-28 实测改过来）

    第一版是「档位 → 类别 → 标题」，理由是"最相关的排最前面"。
    但界面是**分组**的，于是出现了这个分组顺序：

    ```
    文献、选题方案、论文草稿、关键词组、IDR
    ```

    原因：IDR 那一条是包含匹配（tier=1），而文献的第一条是前缀匹配（tier=2），
    于是 IDR 整组被推到了最后。**分组顺序随查询词变化** ——
    同一个用户今天搜「激光」看到 IDR 在最后，明天搜「熔覆」看到 IDR 在第二，
    每次都得多扫一遍才知道去哪个分组找。

    分组本身就是"类别优先于相关度"的表达。既然分了组，组间就该稳定：
    用户第二次用就知道"文献总在最上面"。相关度的价值留在**组内**
    ——每组第一条永远是那一类里最匹配的。

    ## 第三键用标题而不是时间

    时间会让同一个查询在不同时刻给出不同顺序，用户重开面板看到顺序变了
    会以为索引坏了。标题是稳定的。
    """
    return sorted(
        hits,
        key=lambda hit: (
            kind_order.get(hit.kind, 99),
            -hit.tier,
            hit.title,
        ),
    )


# ---------------- 查询 ----------------


@dataclass
class Hit:
    kind: str
    id: str
    title: str
    subtitle: str
    route: str
    tier: int
    #: 原始状态 / 类别（未翻译）。前端 `labels.ts` 负责中文。
    status: str | None = None
    #: 排序用的时间（ISO 字符串，可能为空）。
    #:
    #: 为什么需要它：同一主题生成过几次综述时标题完全相同（
    #: 「文献综述：激光选区熔化…」×4），面板里 4 行字面一样、用户无法区分要哪一条。
    #: 带上时间后一眼能看出先后。前端的 `subtitle` 对综述是「主题」，
    #: 而主题往往就是标题去掉「文献综述：」前缀 —— 起不到区分作用。
    updated_at: str | None = None


@dataclass
class SearchResult:
    hits: list[Hit]
    query: str
    truncated: bool = False
    """是否有某一类被截断（命中数 > PER_KIND）。界面据此提示"还有更多"。"""


#: 转义逻辑挪到 `services/text_search.py`（B3-10）：文献库列表检索也要用，
#: 两份实现的表现差异会变成「同一个搜索框，搜百分号行为不同」。
_escape_like = escape_like


def _search_kind(db: Session, spec: KindSpec, viewer: User, query: str) -> tuple[list[Hit], bool]:
    """查一类实体。返回 (命中, 是否被截断)。"""
    pattern = f"%{_escape_like(query)}%"
    stmt: Select = (
        select(spec.model)
        .where(spec.visibility(viewer), spec.title_col.ilike(pattern, escape="\\"))
        .order_by(spec.order_col.desc())
        .limit(PER_KIND + 1)
    )
    rows = list(db.scalars(stmt).all())
    truncated = len(rows) > PER_KIND
    rows = rows[:PER_KIND]

    hits: list[Hit] = []
    for row in rows:
        title = getattr(row, spec.title_col.key, None) or ""
        if spec.kind == "note":
            # 摘录补上所属文献标题：`DocumentNote` 只有 document_id，
            # 这里多查一次是为了让"摘自哪篇"能直接显示出来。
            document = db.get(Document, row.document_id)
            setattr(row, "_parent_title", document.title if document else None)
        hits.append(
            Hit(
                kind=spec.kind,
                id=str(row.id),
                title=title,
                subtitle=spec.subtitle(row),
                route=spec.route,
                updated_at=(
                    getattr(row, spec.order_col.key, None).isoformat()
                    if getattr(row, spec.order_col.key, None) is not None
                    else None
                ),
                tier=match_tier(title, query),
                status=(
                    getattr(row, spec.status_col.key, None) if spec.status_col is not None else None
                ),
            )
        )
    # 档位为 0 的不会出现（ilike 已经过滤），但保留这层防御：
    # 换数据库时 ilike 的语义可能变，不该让"不匹配"的结果混进列表。
    return [hit for hit in hits if hit.tier > 0], truncated


def search(db: Session, *, viewer: User, query: str) -> SearchResult:
    """全局搜索入口。

    空查询 / 过短查询**不查库**：单字在中文语料上几乎命中全部标题，
    返回一堆噪音比返回空更难用。
    """
    cleaned = (query or "").strip()
    if len(cleaned) < MIN_QUERY_LENGTH:
        return SearchResult(hits=[], query=cleaned)

    kind_order = {spec.kind: index for index, spec in enumerate(_KINDS)}
    all_hits: list[Hit] = []
    truncated = False
    for spec in _KINDS:
        try:
            hits, cut = _search_kind(db, spec, viewer, cleaned)
        except Exception:  # noqa: BLE001
            # 单类失败不该让整个面板空掉：8 类有结果、1 类抛错，
            # 用户仍然能找到他要的东西。记日志而不是抛给前端。
            logger.exception("全局搜索：%s 查询失败", spec.kind)
            continue
        all_hits.extend(hits)
        truncated = truncated or cut

    return SearchResult(hits=rank_hits(all_hits, kind_order), query=cleaned, truncated=truncated)


__all__ = [
    "Hit",
    "KindSpec",
    "MIN_QUERY_LENGTH",
    "PER_KIND",
    "SearchResult",
    "kind_labels",
    "match_tier",
    "rank_hits",
    "search",
]
