"""文献库业务服务：可见性、去重、合并（FR2.1 / FR2.2 / FR2.4）。

可见性规则（visibility）：
- admin 可见全部；
- member 可见「自己上传的全部」+「团队可见」+「公开」；
- guest 可见「自己上传的」+「公开」。
不可见与不存在统一返回 404，避免通过响应差异探测他人私有文献的存在性。

修改规则：仅上传者本人或管理员；否则 403 并写审计（由接口层负责留痕）。
"""

import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import and_, delete, func, nulls_last, or_, select, true, update
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.attachment import AttachmentKind, DocumentAttachment
from app.models.chunk import DocumentChunk
from app.models.document import Document, DocumentVisibility
from app.models.domain import DefectAnnotation, ProcessParameter
from app.models.note import DocumentNote
from app.models.search import SearchHit
from app.models.user import User, UserRole
from app.services import storage, text_search
from app.services.pdf_image_extract import clear_images
from app.services.org_scope import org_condition
from app.services.metadata.dedup import (
    MAX_LENGTH_RATIO,
    MIN_EXTENSION_LEN,
    TITLE_OVERLAP_THRESHOLD,
    build_dedup_key,
    list_to_search_text,
    normalize_doi,
    normalize_tags,
    plausible_extension,
    tags_to_text,
    title_bucket_range,
    title_key,
    title_overlap,
)
from app.services.metadata.types import PaperMetadata

logger = logging.getLogger(__name__)

# 原文补挂（见 attach_fulltext）：只接受 PDF；抽出的文本短于该长度视为「无文本层」，
# 避免把扫描版 PDF 的空壳当成全文入库。
FULLTEXT_SUFFIX = ".pdf"
MIN_FULLTEXT_CHARS = 200


#: 一次「相似标题」查询最多拉多少行回来精算。
#:
#: 桶内已经被长度窗口（`MAX_LENGTH_RATIO`）缩过一次，正常只有几十条；
#: 这个上限是给异常数据（同前缀几千条）兜底的 —— 宁可漏报几条，
#: 也不让一次导入把响应拖到几秒。
SIMILAR_TITLE_SCAN_LIMIT = 300


@dataclass(slots=True)
class DuplicateHit:
    """命中的重复/疑似重复文献。"""

    document: Document
    #: file_hash / doi / title_year（硬同，已跳过新建），
    #: title_only / title_overlap（软同，仅提示、照常入库）
    reason: str
    #: 该文献对请求者是否可见。指纹命中可能来自他人的私有库 —— 此时不暴露归属人。
    visible: bool = True
    #: 软同（`title_overlap`）时的标题包含度；其它原因为 None。
    score: float | None = None


def document_ids_by_dedup(db: Session, user: User) -> dict[str, uuid.UUID]:
    """去重键 → 文献 id（当前用户可见范围）。

    ## 为什么需要它（B3-23）

    `search_hits.document_id` **只在「从这个命中导入」时才会被填**。
    检索时库里已经有的那条，`library_duplicate=True` 但 `document_id` 是空的 ——
    于是任何「按篇做动作」的入口（引用网络、标注、精读）在命中的第一路径上
    都拿不到 id，只能回一句「先在库里找到它」。

    这里按 `dedup_key` 反查一次：命中行与文献行本来就靠这个键判定「同一篇」
    （判重用的也是它），反查结果与判重口径天然一致。
    """
    return {
        str(key): doc_id
        for key, doc_id in db.execute(
            select(Document.dedup_key, Document.id).where(visible_condition(user))
        ).all()
    }


def visible_condition(user: User):
    """构造可见范围过滤条件（供列表查询复用）。

    ## 软删除必须在这里（B3-8，2026-12-04）

    **只在这一处加 `deleted_at IS NULL`，而不是每个调用点各加一遍。**
    这个函数被 list / 搜正文 / 自动补全 / RAG 选文 / 全局搜索等十来处复用；
    让每个调用方自己记得加 = 迟早有一处漏，而漏掉的症状是「删掉的文献又出现在
    检索结果里」—— 用户会以为是删除失败。

    admin 分支也要排除：管理员看的是「全部人的文献」，不是「包括已删除的文献」。
    要恢复已删除的文献走专门的回收站入口（暂未做，删除前会二次确认）。
    """
    active = Document.deleted_at.is_(None)

    # 机构条件先叠上（M3，2026-12-13）：超管拿到恒真，其余人限制在本科机构的成员内。
    # **放在所有分支之前**，是为了让「每个分支都要记得加机构」这件事不可能发生 ——
    # 这正是本函数存在的理由（见上方 docstring）。
    org = org_condition(user, Document.owner_id)

    if user.role == UserRole.admin.value:
        # 超管：org 已是 true()，等价于原来的「只看未删除」
        return and_(active, org)

    if user.role == UserRole.org_admin.value:
        # 校管：本校全部文献（含他人 private —— 校内管理需要能核查）
        return and_(active, org)

    if user.role == UserRole.guest.value:
        # 访客：本人 + public。**不跨机构** —— 机构条件已把范围限住
        return and_(
            active,
            org,
            or_(
                Document.owner_id == user.id,
                Document.visibility == DocumentVisibility.public.value,
            ),
        )

    return and_(
        active,
        org,
        or_(
            Document.owner_id == user.id,
            Document.visibility.in_(
                [DocumentVisibility.team.value, DocumentVisibility.public.value]
            ),
        ),
    )


def keyword_condition(keyword: str):
    """关键词命中条件（B3-10）：**元数据 + 正文片段**。

    ## 检索范围

    | 来源 | 说明 |
    |---|---|
    | 标题 / 摘要 / 期刊 / DOI | 原有四个字段 |
    | 作者（`authors_text`） | B3-10 新增。搜「张三」「Smith」都能命中 |
    | 关键词（`keywords_text`） | 原作者给的关键词列表。搜的是文献自带的关键词，不是用户标签 |
    | 正文（`document_chunks`） | B3-10 新增。用户记得某句话、过来贴一段 |

    ## 为什么正文用 `EXISTS` 而不是 JOIN

    JOIN 会让「正文里出现 3 次的文献」在结果里出现 3 行，`total` 也跟着翻 3 倍；
    而用户要的是「哪些文献提到了这个词」。`DISTINCT` 能去重，但要额外排序，
    且 `LIMIT/OFFSET` 是在去重前的行集上切 —— 翻页会漏行。

    EXISTS 是「这篇文献有没有任一块命中」，语义正好，且不改变每篇一行。

    ## 为什么不走 `/rag/search` 的查询扩展

    那条路径会做 bigram 切分 + 领域词表映射（中文问题 → 英文检索词），
    适合「问一个问题、要相关片段」。而这里是**列表筛选**：
    用户贴的是他记得的原话，扩展之后反而会出现「结果里有它但哪都对不上」，
    比搜不到更让人困惑。要语义检索走 `/rag/search`。

    ## 正文为什么是 `text_search` 且小写

    `document_chunks.text_search` 是 `text` 的小写副本（见 `models/chunk.py`），
    存在的意义就是让 SQLite / PostgreSQL 两边都做大小写不敏感的子串匹配。
    传小写关键词即可，不需要 `lower()` 函数包列 —— 包了会让索引失效。

    ## 空关键词

    返回 `true()`（不过滤）而不是抛错：调用方可能拿到 `"  "`，
    那不叫「搜空格」，叫「没搜」。
    """
    raw = keyword.strip()
    if raw == "":
        return true()

    pattern = text_search.like_pattern(raw)
    body_hit = (
        select(DocumentChunk.id)
        .where(
            DocumentChunk.document_id == Document.id,
            DocumentChunk.text_search.like(
                text_search.like_pattern(raw.lower()), escape="\\"
            ),
        )
        .exists()
    )
    return or_(
        Document.title.ilike(pattern, escape="\\"),
        Document.authors_text.ilike(pattern, escape="\\"),
        Document.abstract.ilike(pattern, escape="\\"),
        Document.venue.ilike(pattern, escape="\\"),
        Document.doi.ilike(pattern, escape="\\"),
        Document.keywords_text.ilike(pattern, escape="\\"),
        body_hit,
    )


#: 自动补全的最短输入长度（B3-11）。
#:
#: 1 个字会让几乎所有文献都命中，返回什么都对、也都没用；
#: 而用户打第一个字时本来也还不知道自己要搜什么。2 个字是「已有明确意图」的最小信号。
SUGGEST_MIN_CHARS = 2

#: 自动补全一次最多返回的条数（B3-11 判据：≤8）。
SUGGEST_LIMIT = 8


def suggest_documents(
    db: Session, user: User, keyword: str, limit: int = SUGGEST_LIMIT
) -> list[Document]:
    """检索框自动补全（B3-11）：按标题 / 作者给出候选文献。

    ## 为什么分两段查，而不是一条 `%q%`

    **前缀命中才是用户的意图**：打「激光选区」时他要的是「激光选区熔化…」，
    不是「…某某…激光选区…」这种中途出现的。而前缀是唯一能用索引的形态
    （`title LIKE 'x%'` 走 `COLLATE NOCASE` 索引，`%x%` 必然全表扫）。

    所以：先按前缀取，**不够 limit 才用子串补**。补的那部分排在前缀结果之后 ——
    用户看到的顺序就是「最像我要的」优先。中文标题里关键词常在中段
    （「激光选区熔化」里的「选区熔化」），只留前缀会让人以为「库里有这篇但搜不到」，
    所以子串这一段不能省。

    ## 为什么只搜标题和作者

    补全要的是「**那一篇**」。摘要 / 正文命中往往是一批，列出来对「挑一篇」没帮助，
    反而让下拉变成第二个搜索结果页。要全文检索走列表本身。

    ## 排除条件

    可见性用 `visible_condition`（含软删除），与列表同一口径 ——
    否则补全会把已删除 / 别人的私有文献当作候选列出来，点进去 404。
    """
    text = keyword.strip()
    if len(text) < SUGGEST_MIN_CHARS:
        return []

    pattern_escape = "\\"
    started = text_search.like_pattern(text)  # %关键词%
    prefix = text_search.escape_like(text) + "%"

    base = select(Document).where(visible_condition(user))
    found: list[Document] = list(
        db.scalars(
            base.where(Document.title.like(prefix, escape=pattern_escape))
            # 新的优先：同名文献里用户多半在找刚入库的那篇。
            # `id` 兜底只是为了让「同一批数据两次查询顺序一致」，与 B3-2 同理。
            .order_by(nulls_last(Document.year.desc()), Document.id.asc())
            .limit(limit)
        ).all()
    )
    if len(found) >= limit:
        return found

    seen = [item.id for item in found]
    rest = db.scalars(
        base.where(
            or_(
                Document.title.ilike(started, escape=pattern_escape),
                Document.authors_text.ilike(started, escape=pattern_escape),
            ),
            Document.id.not_in(seen) if seen else true(),
        )
        .order_by(nulls_last(Document.year.desc()), Document.id.asc())
        .limit(limit - len(found))
    ).all()
    return found + list(rest)


def is_visible(user: User, document: Document) -> bool:
    """单条文献的可见性判定。

    ## 这份实现必须与 `visible_condition` 保持一致

    同一件事有两份实现（一份 SQL 条件、一份 Python 判定），这是**已知的重复**：
    `visible_condition` 要能进 `.where()`，`is_visible` 要能对一个已加载的对象
    直接判断，两者无法合一。但两份不一致的后果很具体 ——
    **列表里看不到的文献，按 id 直取却打得开**（或反过来）。

    2026-12-13 加机构维度时就踩了一次：`visible_condition` 改了、
    `is_visible` 忘了改，于是「校管看得到本校全部数据」这条只对列表生效，
    单条判定仍按旧规则走。`test_org_isolation.py` 里
    `test_org_admin_sees_whole_own_org_but_not_others` 当场抓到。

    **改任何一边都必须改另一边**，并跑 `test_org_isolation.py`。
    """
    # 机构维度先判：跨机构的，一眼都不能看（超管例外）
    if not _same_org_as_document(user, document):
        return False

    if user.role in (UserRole.admin.value, UserRole.org_admin.value):
        return True
    if document.owner_id == user.id:
        return True
    if document.visibility == DocumentVisibility.public.value:
        return True
    return (
        document.visibility == DocumentVisibility.team.value
        and user.role in (UserRole.member.value, UserRole.mentor.value)
    )


def _same_org_as_document(user: User, document: Document) -> bool:
    """文献的所有者与用户是否同机构（超管恒真）。

    ## 为什么不用 `document.owner`

    `Document` **没有定义任何 relationship**（`models/document.py` 里刻意如此，
    见 `delete_document` 的 docstring：从表也没配级联，全靠手工清理）。
    所以这里必须靠 `owner_id`。

    ## 为什么把 owner_id → org_id 的映射缓存起来

    `is_visible` 只判单条，但调用方常常是循环（`[d for d in docs if is_visible(...)]`）。
    每次一条 SQL 会让「列表页 20 条」变成 20 次查询。这里用一个
    **进程内短缓存** 挡住 —— 机构的归属是极低频变更的数据，几秒的过期无影响。

    缓存键用 `owner_id`，值用 `org_id`（或哨兵 `_MISSING` 表示查不到这个人）。
    """
    from app.services.org_scope import is_super_admin  # noqa: PLC0415 - 避免循环导入

    if is_super_admin(user):
        return True
    my_org = user.org_id
    if my_org is None:
        return False

    owner_org = _owner_org_cached(document)
    return owner_org is not None and owner_org == my_org


#: owner_id → org_id 的进程内缓存。`None` 表示「查过了，这个人没有机构」。
_OWNER_ORG: dict[uuid.UUID, uuid.UUID | None] = {}
_OWNER_ORG_MAX = 4096


def _owner_org_cached(document: Document) -> uuid.UUID | None:
    """按文献的 owner_id 取机构，带进程内缓存。

    ## 必须用 `object_session` 而不是 `SessionLocal()`

    2026-12-13 踩过：先写成 `SessionLocal()`，测试立刻失败 ——
    测试库是 `sqlite:///:memory:`，新开一个 session 就是**另一个空库**，
    查出来永远是 None，于是所有文献都被判成"跨机构"、谁都看不到。
    这与 `job_runner` 那条注释是同一个坑（后台任务与请求不用同一个会话）。

    `object_session(document)` 拿到的是**加载这条文献的那个会话**，
    在生产与测试里都正确。取不到（游离对象）时保守返回 None → 判为跨机构。

    ## 为什么要缓存

    `is_visible` 常被循环调用（列表里逐条判）。每条一次 SQL 会让
    「20 条的列表页」变成 20 次查询。机构归属是极低频变更的数据，进程内缓存足够。
    """
    if document.owner_id in _OWNER_ORG:
        return _OWNER_ORG[document.owner_id]
    if len(_OWNER_ORG) >= _OWNER_ORG_MAX:
        _OWNER_ORG.clear()

    from sqlalchemy.orm import object_session  # noqa: PLC0415

    session = object_session(document)
    if session is None:
        return None
    org = session.execute(
        select(User.org_id).where(User.id == document.owner_id)
    ).scalar_one_or_none()
    _OWNER_ORG[document.owner_id] = org
    return org


def clear_owner_org_cache() -> None:
    """清缓存。测试与「用户换机构」之后必须调 —— 否则会读到旧机构。"""
    _OWNER_ORG.clear()


def can_modify(user: User, document: Document) -> bool:
    """是否可修改/删除该文献。"""
    return user.role == UserRole.admin.value or document.owner_id == user.id


def get_visible(db: Session, user: User, document_id: uuid.UUID) -> Document:
    """按可见范围读取文献，不可见按不存在处理。"""
    document = db.get(Document, document_id)
    if document is None or not is_visible(user, document):
        raise ApiError(404, "DOCUMENT_NOT_FOUND", "文献不存在或您无权访问")
    return document


def get_modifiable(db: Session, user: User, document_id: uuid.UUID) -> Document:
    """读取并要求可修改（用于编辑/删除/合并）。"""
    document = get_visible(db, user, document_id)
    if not can_modify(user, document):
        raise ApiError(403, "PERMISSION_DENIED", "只能修改自己上传的文献")
    return document


def find_owned_duplicate(
    db: Session,
    *,
    owner_id: uuid.UUID,
    dedup_key: str,
    file_sha256: str | None = None,
) -> DuplicateHit | None:
    """在同一上传者范围内查找重复：优先文件指纹，其次元数据键。"""
    if file_sha256:
        existing = db.scalar(
            select(Document).where(
                Document.owner_id == owner_id, Document.file_sha256 == file_sha256
            )
        )
        if existing is not None:
            return DuplicateHit(document=existing, reason="file_hash")

    existing = db.scalar(
        select(Document).where(Document.owner_id == owner_id, Document.dedup_key == dedup_key)
    )
    if existing is not None:
        reason = "doi" if dedup_key.startswith("doi:") else "title_year"
        return DuplicateHit(document=existing, reason=reason)
    return None


def find_possible_duplicates(
    db: Session,
    *,
    requester: User,
    metadata: PaperMetadata,
    file_sha256: str | None = None,
    exclude_id: uuid.UUID | None = None,
    limit: int = 5,
) -> list[DuplicateHit]:
    """查找疑似重复（跨用户，用于提示合并）。

    匹配分三条路，边界不同：

    - **元数据（标题 / DOI）只在本人的可见范围内查**。看不见的私有文献连存在性都不该暴露。
    - **文件指纹不受可见性限制**。sha256 相同就是同一份字节，而请求者手里正拿着这份文件 ——
      告诉他「库里已有同一份」不泄露内容；反过来，标题/DOI 都可能抽错（首页基金标注、
      扫描件无 DOI），只有指纹是确定的。2026-11-22 功能测试就是靠这条发现的漏洞：
      member-a 存过的 PDF，member-b 再传一次，因为标题被抽成「国家社会科学基金重大项目」，
      两个条件同时落空，于是静默多存一份。
    - **标题相似（B3-9 软同）也只在可见范围内查**，且只提示不拦 —— 见
      `_find_similar_title_hits`。

    命中后 `visible` 标出该文献对请求者是否可见，由 DTO 决定要不要露出归属人。
    """
    metadata_conditions = []
    normalized_title = title_key(metadata.title)
    if normalized_title:
        metadata_conditions.append(Document.title_key == normalized_title)
    normalized_doi = normalize_doi(metadata.doi)
    if normalized_doi:
        metadata_conditions.append(Document.dedup_key == f"doi:{normalized_doi}")

    clauses = []
    if metadata_conditions:
        clauses.append(and_(visible_condition(requester), or_(*metadata_conditions)))
    if file_sha256:
        clauses.append(Document.file_sha256 == file_sha256)

    hits: list[DuplicateHit] = []
    if clauses:
        stmt = select(Document).where(or_(*clauses))
        if exclude_id is not None:
            stmt = stmt.where(Document.id != exclude_id)
        rows = db.scalars(stmt.limit(limit)).all()

        for row in rows:
            # 原因按「最有说服力」排序：指纹 > DOI > 标题，避免同一份文件显示成「标题相同」
            if file_sha256 and row.file_sha256 == file_sha256:
                reason = "file_hash"
            elif normalized_doi and row.dedup_key == f"doi:{normalized_doi}":
                reason = "doi"
            elif row.year != metadata.year:
                # 标题归一化后相同、但 `dedup_key` 不同 —— 只可能是**年份不同**。
                # 这就是「预印本 2023 + 正刊 2024 标题一字不差」的形态。
                #
                # 不能报成 `title_year`：那个标签的字面意思是「标题与年份都相同」，
                # 而这里恰恰是年份不同。用户看到「年份相同」会直接去合并，
                # 而这两条其实是一篇工作的两个版本（页码、结论都可能不同）。
                reason = "title_only"
            else:
                # 跨用户的同名同年文献（自己库里的同名同年会被硬同拦掉）
                reason = "title_year"
            hits.append(
                DuplicateHit(document=row, reason=reason, visible=is_visible(requester, row))
            )

    # 软同补一轮。已经用「标题全等 / DOI 全等」报过的不再重复报 ——
    # 同一条文献在结果列表里出现两次，用户会以为库里有三篇。
    seen = {hit.document.id for hit in hits}
    if exclude_id is not None:
        seen.add(exclude_id)
    hits.extend(
        _find_similar_title_hits(
            db,
            requester=requester,
            metadata=metadata,
            exclude_ids=seen,
            limit=max(0, limit - len(hits)),
        )
    )
    return hits


def _find_similar_title_hits(
    db: Session,
    *,
    requester: User,
    metadata: PaperMetadata,
    exclude_ids: set[uuid.UUID],
    limit: int,
) -> list[DuplicateHit]:
    """标题「高度相似但不相同」的疑似重复（B3-9 软同）。

    ## 为什么不合并

    命中软同的文献**照常入库**，只在导入结果里标出来让用户确认。原因是真实数据里
    软同有两类完全相反的情形：

    - 真重复：预印本 vs 正刊（标题词序/单复数变了）、加副标题、英文加「: a review」。
      合并是对的，但**合并会删掉一条**，而预印本与正式版在页码、甚至结论上都可能不同；
    - 假重复：同课题组换了材料（Cu-Cr / 纯钛 / 高熵合金），标题共享一长串工艺套话。

    自动合并的代价是「用户以为自己只有一篇、实际丢了两篇」，而这个操作不可撤销；
    不合并的代价只是多一条记录。所以这里**只标不并**（`metadata/dedup.py` 模块注释）。

    ## 为什么先分桶再精算

    包含度是 O(标题长度) 的集合运算，全库两两比在几千篇上要几十秒。
    先用 `title_key` 前 4 字做索引范围查询（走 B-tree），再用长度窗口
    （`MAX_LENGTH_RATIO`）砍一刀，最后才对剩下的几十条算包含度。
    """
    key = title_key(metadata.title)
    if limit <= 0 or len(key) < MIN_EXTENSION_LEN:
        return []
    band = title_bucket_range(key)
    if band is None:
        return []
    low, high = band

    # 长度窗口放在 SQL 里：同前缀的英文标题可能有上千条（"micr…"），
    # 拉回来再过滤纯属浪费。`length()` 在 SQLite 与 PG 上同名。
    key_len = len(key)
    low_len = max(MIN_EXTENSION_LEN, int(key_len / MAX_LENGTH_RATIO))
    high_len = int(key_len * MAX_LENGTH_RATIO) + 1

    rows = db.scalars(
        select(Document)
        .where(
            and_(
                visible_condition(requester),
                Document.title_key >= low,
                Document.title_key < high,
                func.length(Document.title_key).between(low_len, high_len),
            )
        )
        # 同分时优先报最近的：越晚入库越可能是「刚导重了」
        .order_by(Document.created_at.desc())
        .limit(SIMILAR_TITLE_SCAN_LIMIT)
    ).all()

    hits: list[DuplicateHit] = []
    for row in rows:
        if row.id in exclude_ids:
            continue
        other_key = row.title_key or title_key(row.title)
        if other_key == key:
            # 完全同标题：已经在上面按 `title_only` / `title_year` 报过，
            # 这里再报一次会让同一条文献在结果里出现两遍
            continue
        if not plausible_extension(key, other_key):
            continue
        score = title_overlap(metadata.title, row.title)
        if score < TITLE_OVERLAP_THRESHOLD:
            continue
        hits.append(
            DuplicateHit(
                document=row,
                reason="title_overlap",
                visible=is_visible(requester, row),
                score=score,
            )
        )

    hits.sort(key=lambda hit: -(hit.score or 0.0))
    return hits[:limit]


def build_document(
    *,
    owner: User,
    metadata: PaperMetadata,
    source_type: str,
    visibility: str,
    tags: list[str],
    file_key: str | None = None,
    file_name: str | None = None,
    file_size: int | None = None,
    file_sha256: str | None = None,
    source: str | None = None,
) -> Document:
    """由元数据构造文献实体（不入库）。

    `source` 是来源渠道（crossref/pubmed/arxiv/ris/pdf…，B3-8），
    与 `source_type`（录入方式枚举）不是一回事 —— 见 `models/document.py`。
    """
    normalized_doi = normalize_doi(metadata.doi)
    return Document(
        title=(metadata.title or "未命名文献").strip()[:512],
        authors=list(metadata.authors),
        year=metadata.year,
        venue=metadata.venue,
        doi=normalized_doi,
        abstract=metadata.abstract,
        keywords=list(metadata.keywords),
        url=metadata.url,
        source_type=source_type,
        metadata_confidence=metadata.confidence,
        # 卷 / 期 / 页 / 出版方（B3-8）：GB/T 7714 要用，此前抓到了没存
        volume=metadata.volume,
        issue=metadata.issue,
        pages=metadata.pages,
        publisher=metadata.publisher,
        # 可检索文本（B3-8）：与 JSON 列同源写入，有测试钉两者一致
        authors_text=list_to_search_text(metadata.authors),
        keywords_text=list_to_search_text(metadata.keywords),
        source=source,
        file_key=file_key,
        file_name=file_name,
        file_size=file_size,
        file_sha256=file_sha256,
        dedup_key=build_dedup_key(
            doi=normalized_doi, title=metadata.title, year=metadata.year
        ),
        title_key=title_key(metadata.title),
        tags=normalize_tags(tags),
        tags_text=tags_to_text(tags),
        owner_id=owner.id,
        visibility=visibility,
    )


def delete_document(db: Session, document: Document) -> None:
    """删除文献，并清理它派生的全部数据。

    为什么必须手工清理（这段注释是给未来的自己看的）：

    `Document` 没有定义任何 relationship，从表也没配 ORM 级联；数据库层虽然
    迁移里写了 `ON DELETE CASCADE`，但 SQLite 默认 `PRAGMA foreign_keys=OFF`，
    实际并不生效。只调 `db.delete(document)` 会把分块、参数、缺陷、笔记全部留成孤儿：
    检索因为 `INNER JOIN documents` 不会命中它们，于是既不报错也不可见，只是表无限膨胀。

    清理顺序有依赖：参数/缺陷通过 `chunk_id` 引用分块，必须早于分块删除。
    """
    document_id = document.id

    for model in (ProcessParameter, DefectAnnotation):
        db.execute(
            delete(model)
            .where(model.document_id == document_id)
            .execution_options(synchronize_session=False)
        )

    # 文献没了，挂在它下面的笔记已无归属，随文献一起删除
    db.execute(
        delete(DocumentNote)
        .where(DocumentNote.document_id == document_id)
        .execution_options(synchronize_session=False)
    )

    # 附件行也要清（B3-5）：留着的话附件表里会有一批指向不存在文献的孤儿，
    # 而「按文献查附件」永远查不到它们，等于只增不减。
    # **磁盘文件**由调用方按 file_key 清理，附件的物理文件在这里一并删。
    attachment_keys = [
        row.file_key
        for row in db.scalars(
            select(DocumentAttachment).where(
                DocumentAttachment.document_id == document_id
            )
        ).all()
    ]
    db.execute(
        delete(DocumentAttachment)
        .where(DocumentAttachment.document_id == document_id)
        .execution_options(synchronize_session=False)
    )

    # 检索命中属于「检索历史」，不随文献消失，只断开对文献的引用
    db.execute(
        update(SearchHit)
        .where(SearchHit.document_id == document_id)
        .values(document_id=None)
        .execution_options(synchronize_session=False)
    )

    db.execute(
        delete(DocumentChunk)
        .where(DocumentChunk.document_id == document_id)
        .execution_options(synchronize_session=False)
    )

    storage.delete(document.file_key)
    # 附件文件也删（B3-5）。**单独兜异常**：附件是附带产物，
    # 它删不掉不该让「删文献」失败 —— 与下面 clear_images 同一条理由。
    for key in attachment_keys:
        if key == document.file_key:
            continue  # 原文上面已经删过，重复删只会多一条 warning
        try:
            storage.delete(key)
        except (OSError, SystemExit) as exc:
            logger.warning("清理文献 %s 的附件失败，继续删除：%s", document_id, exc)
    # 图表提取的产物挂在 pdf-images/{document_id}/ 下，不随 file_key 走，
    # 必须单独清一遍。漏了这一步的话，删文献只删 PDF、图表留在磁盘上无限堆积
    # （11-12 实测：抽 6 次存 6 份，删文献后 12 张 png 全部残留）。
    #
    # 这里必须自己接住异常，不能指望 clear_images 内部全包住：
    # 「删文献」是用户的主操作，磁盘清理只是附带。清理失败顶多留几个文件，
    # 但异常冒出去会让用户看到「删不掉」并反复重试。
    try:
        clear_images(document_id)
    except (OSError, SystemExit) as exc:
        logger.warning("清理文献 %s 的图表失败，继续删除：%s", document_id, exc)

    db.delete(document)
    db.commit()


# ---------------------------------------------------------------------------
# 附件（B3-5）
# ---------------------------------------------------------------------------


def _sync_fulltext_attachment(
    db: Session,
    *,
    document: Document,
    actor: User,
    file_key: str,
    filename: str,
    size: int | None,
) -> DocumentAttachment:
    """把原文文件同步成一行 `kind=fulltext` 附件（有则更新，无则新建）。

    ## 为什么不是「先删后插」

    每次补挂都换新 id 的话，附件表会长出一串历史版本，而用户看到的
    「原文 PDF」变成好几条同名文件。保留同一行、更新 key，语义是「原文换了一版」。
    """
    existing = db.scalar(
        select(DocumentAttachment).where(
            DocumentAttachment.document_id == document.id,
            DocumentAttachment.kind == AttachmentKind.fulltext,
        )
    )
    if existing is None:
        row = DocumentAttachment(
            document_id=document.id,
            kind=AttachmentKind.fulltext,
            file_key=file_key,
            filename=filename,
            size=size,
            content_type="application/pdf",
            uploaded_by=actor.id,
        )
        db.add(row)
    else:
        existing.file_key = file_key
        existing.filename = filename
        existing.size = size
        existing.uploaded_by = actor.id
        row = existing
    db.commit()
    db.refresh(row)
    return row


def list_attachments(db: Session, document: Document) -> list[DocumentAttachment]:
    """某篇文献的全部附件，按上传时间正序。

    **不返回「虚拟的原文行」**：如果 `file_key` 有值但附件表里没有对应行
    （0028 迁移之前上传的、或迁移漏了），这里补一条内存里的记录，
    否则界面会显示「没有附件」而阅读器却能打开原文 —— 自相矛盾。
    """
    rows = list(
        db.scalars(
            select(DocumentAttachment)
            .where(DocumentAttachment.document_id == document.id)
            .order_by(DocumentAttachment.created_at.asc())
        ).all()
    )
    has_fulltext = any(row.kind == AttachmentKind.fulltext for row in rows)
    if document.file_key and not has_fulltext:
        # 不写库：这是「存量数据的视图兜底」，写库会把只读接口变成写接口
        rows.insert(
            0,
            DocumentAttachment(
                id=uuid.uuid4(),
                document_id=document.id,
                kind=AttachmentKind.fulltext,
                file_key=document.file_key,
                filename=document.file_name or "原文.pdf",
                size=document.file_size,
                content_type="application/pdf",
                uploaded_by=document.owner_id,
                created_at=document.created_at,
            ),
        )
    return rows


def add_attachment(
    db: Session,
    *,
    actor: User,
    document: Document,
    stream,
    filename: str,
    kind: str,
    max_bytes: int,
) -> DocumentAttachment:
    """挂一个附件（**不重建分块、不碰 `file_key`**）。

    与 `attach_fulltext` 的分工：那个是「给这篇文献补原文，要能全文检索」，
    这个是「再挂一个文件」（补充材料、数据集、录用函）。
    传 `kind=fulltext` 走这个接口**不会**重建分块 —— 想全文检索请用补挂入口，
    否则「上传了原文但搜不到正文」而且没有任何提示。
    """
    try:
        stored = storage.save_stream(
            stream, filename=filename, owner_id=actor.id, max_bytes=max_bytes
        )
    except storage.FileTooLargeError as exc:
        raise ApiError(413, "FILE_TOO_LARGE", str(exc)) from exc
    except storage.StorageError as exc:
        raise ApiError(500, "STORAGE_ERROR", str(exc)) from exc

    return add_attachment_from_stored(
        db, actor=actor, document=document, stored=stored, kind=kind
    )


def add_attachment_from_stored(
    db: Session,
    *,
    actor: User,
    document: Document,
    stored: storage.StoredFile,
    kind: str,
    content_type: str | None = None,
) -> DocumentAttachment:
    """把**已经落盘**的文件挂成附件（B3-9）。

    与 `add_attachment` 的分工：那个负责落盘，这个只管写行。分开是因为有一条
    路径文件已经在了 —— 上传判重降级（PDF 抽不到文本层时改为挂成附件），
    那时再走 `add_attachment` 会把同一份字节存第二遍。
    """
    row = DocumentAttachment(
        document_id=document.id,
        kind=(kind or AttachmentKind.other).strip()[:24] or AttachmentKind.other,
        file_key=stored.key,
        filename=stored.name,
        size=stored.size,
        content_type=content_type,
        uploaded_by=actor.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def delete_attachment(
    db: Session, *, document: Document, attachment_id: uuid.UUID
) -> bool:
    """删一个附件并清理磁盘文件。返回是否删掉了。

    `kind=fulltext` 的行**不许从这个入口删**：删了附件行而 `file_key` 还在，
    列表说没原文、阅读器还能打开 —— 自相矛盾。要换原文走补挂入口（会替换）。
    """
    row = db.get(DocumentAttachment, attachment_id)
    if row is None or row.document_id != document.id:
        return False
    if row.kind == AttachmentKind.fulltext:
        raise ApiError(
            409,
            "FULLTEXT_ATTACHMENT_PROTECTED",
            "原文不能在这里删除。要更换原文请用「补挂原文」，它会替换旧文件",
        )
    file_key = row.file_key
    db.delete(row)
    db.commit()
    storage.delete(file_key)
    return True


def attach_fulltext(
    db: Session,
    *,
    actor: User,
    document: Document,
    stream,
    filename: str,
    max_bytes: int,
    request=None,
) -> tuple[Document, int, bool]:
    """给已有文献**补挂原文 PDF** 并立即重建分块，返回 (文献, 分块数, 是否替换了旧原文)。

    为什么需要它（数据侧关键缺口）：
    通过 DOI / 链接 / BibTeX 导入的文献只有「元数据 + 摘要」分块（source=metadata），
    用户手里即使有原文 PDF，重新上传也会被判为「重复」而丢弃文件——全文永远进不了检索。
    本函数提供明确的补挂入口，把用户**自己合法持有的原文**接入全文检索。

    约束与如实性：
    - 只接受 PDF：分块取文本时按 PDF 解析（`resolve_document_text`）；
    - **先落盘、抽取失败即清理**：扫描版/无文本层 PDF 返回 422，且不改动文献任何已有状态；
    - 已有原文时替换并删除旧文件，避免孤儿文件堆积；
    - 成功后立即 `build_chunks`，因此全文**当场可被检索**（分块 source=pdf），
      并由调用方写审计（动作 `document.fulltext.attach`）。
    """
    if Path(filename or "").suffix.lower() != FULLTEXT_SUFFIX:
        raise ApiError(415, "UNSUPPORTED_FILE_TYPE", "原文补挂目前只支持 PDF 文件")

    try:
        stored = storage.save_stream(
            stream, filename=filename, owner_id=actor.id, max_bytes=max_bytes
        )
    except storage.FileTooLargeError as exc:
        raise ApiError(413, "FILE_TOO_LARGE", str(exc)) from exc
    except storage.StorageError as exc:
        raise ApiError(500, "STORAGE_ERROR", str(exc)) from exc

    return adopt_stored_fulltext(db, actor=actor, document=document, stored=stored)


def adopt_stored_fulltext(
    db: Session,
    *,
    actor: User,
    document: Document,
    stored: storage.StoredFile,
    keep_file_on_fail: bool = False,
) -> tuple[Document, int, bool]:
    """把**已经落盘**的 PDF 认作某篇文献的原文（抽全文 + 重建分块）。

    ## 为什么从 `attach_fulltext` 抽出来（B3-9）

    上传路径有一个绕不开的场景：用户先通过 DOI / 手工录入建了「只有元数据」的一条，
    过两天把同一篇的 PDF 直接拖进「上传」框。判重会命中那一篇 —— 按老逻辑
    「判为重复 → 丢弃刚上传的文件」，用户的 PDF 就这么没了（`upload_document`
    里那句 `storage.delete(stored.key)`）。

    正确行为是「这篇已经有了，把 PDF 挂上去」。但上传路径**文件已经落盘**
    （要先算 sha256 才能判重），再调 `attach_fulltext` 会把它存第二份。
    所以把「落盘之后的所有事」拆成这个函数，两条路径共用：
    - `attach_fulltext`：接收流 → 落盘 → 调本函数；
    - `upload_document`：复用已落盘的 `stored` → 直接调本函数。

    ## `keep_file_on_fail`

    抽取失败（扫描版 / 无文本层）时默认清理文件 —— 那是 `attach_fulltext` 的语义：
    文件是这次请求刚传的，失败就该回滚，不留残留。

    但上传路径要传 `True`：调用方还要把这个文件降级挂成普通附件
    （用户传的是他自己的文献，抽不到文本不代表文件没价值）。清理与否交给调用方决定。

    ## 失败时不改文献状态

    抽文本、校验长度都在**写 `file_key` 之前**。所以 422 之后文献仍是「只有元数据」，
    不会出现「file_key 写了一半、分块还是旧的」这种半成品状态。
    """
    from app.services.metadata.pdf import MetadataExtractionError, extract_pdf_text

    try:
        text = extract_pdf_text(storage.resolve(stored.key))
    except MetadataExtractionError as exc:
        if not keep_file_on_fail:
            storage.delete(stored.key)
        raise ApiError(422, "PDF_PARSE_FAILED", f"无法解析该 PDF：{exc}") from exc

    if len(text.strip()) < MIN_FULLTEXT_CHARS:
        if not keep_file_on_fail:
            storage.delete(stored.key)
        raise ApiError(
            422,
            "PDF_NO_TEXT_LAYER",
            "该 PDF 抽不到文本层（可能是扫描版或纯图片），无法用于全文检索；"
            "请改用含文本层的原文，或改为补充摘要",
        )

    from app.services import chunking

    previous_key = document.file_key
    document.file_key = stored.key
    document.file_name = stored.name
    document.file_size = stored.size
    document.file_sha256 = stored.sha256
    db.commit()
    db.refresh(document)

    # 同步 fulltext 附件行（B3-5）：附件表要能列出「这篇有原文」，
    # 而原文的真实指针仍是 `document.file_key`（兼容期，见 models/attachment.py）。
    # **双写而不是只写附件表**：读原文的 6 处还看 file_key，只写附件表等于没写。
    _sync_fulltext_attachment(
        db,
        document=document,
        actor=actor,
        file_key=stored.key,
        filename=stored.name,
        size=stored.size,
    )

    chunks = chunking.build_chunks(db, document)
    replaced = bool(previous_key and previous_key != stored.key)
    if replaced:
        storage.delete(previous_key)

    logger.info(
        "原文补挂完成：文献=%s 字符数=%s 分块数=%s 替换旧原文=%s",
        document.id,
        len(text),
        chunks,
        replaced,
    )
    return document, chunks, replaced


def merge_documents(db: Session, target: Document, sources: list[Document]) -> Document:
    """把 sources 合并进 target：补全字段、并集标签、接管文件，并迁移从表数据。

    合并不可逆，合并前后的信息（被合并条目的 id 与标题）由接口层写入审计日志以便追溯。

    关键点：合并**必须连同派生数据一起迁移**。早期实现只搬元数据，`db.delete(source)`
    之后 source 的分块仍指向一个已不存在的文献——检索走 `INNER JOIN documents`
    会直接把它们过滤掉，表现就是「合并完，被合并那篇的正文再也搜不到」；
    笔记同理，从界面上永久消失且没有恢复入口。
    """
    for source in sources:
        if source.id == target.id:
            continue
        _absorb(target, source)
        _migrate_children(db, target=target, source=source)
        db.delete(source)
    db.commit()
    db.refresh(target)
    return target


def _migrate_children(db: Session, *, target: Document, source: Document) -> None:
    """把 source 派生的数据迁到 target。

    顺序要求：先迁分块并**保持 chunk.id 不变**，参数与缺陷的 `chunk_id` 才不会悬空；
    再迁参数/缺陷，最后迁笔记与检索命中。
    """
    _migrate_chunks(db, target=target, source=source)

    # 参数唯一键是 (document_id, canonical, char_start, char_end)。
    # 先把 target 已有的键读成一个集合，再逐条判定：重复的直接丢弃，其余改挂。
    # 用集合而不是逐条 SELECT，避免一次合并打出 N 次查询。
    existing_params: set[tuple[str, int, int]] = {
        (row[0], row[1], row[2])
        for row in db.execute(
            select(
                ProcessParameter.canonical,
                ProcessParameter.char_start,
                ProcessParameter.char_end,
            ).where(ProcessParameter.document_id == target.id)
        ).all()
    }
    for row in db.scalars(
        select(ProcessParameter).where(ProcessParameter.document_id == source.id)
    ).all():
        key = (row.canonical, row.char_start, row.char_end)
        if key in existing_params:
            db.delete(row)
            continue
        row.document_id = target.id
        existing_params.add(key)

    # 缺陷唯一键是 (document_id, canonical, char_start)
    existing_defects: set[tuple[str, int]] = {
        (row[0], row[1])
        for row in db.execute(
            select(DefectAnnotation.canonical, DefectAnnotation.char_start).where(
                DefectAnnotation.document_id == target.id
            )
        ).all()
    }
    for row in db.scalars(
        select(DefectAnnotation).where(DefectAnnotation.document_id == source.id)
    ).all():
        key = (row.canonical, row.char_start)
        if key in existing_defects:
            db.delete(row)
            continue
        row.document_id = target.id
        existing_defects.add(key)

    # 笔记与检索命中没有唯一键冲突，直接改挂
    db.execute(
        update(DocumentNote)
        .where(DocumentNote.document_id == source.id)
        .values(document_id=target.id)
        .execution_options(synchronize_session=False)
    )
    db.execute(
        update(SearchHit)
        .where(SearchHit.document_id == source.id)
        .values(document_id=target.id)
        .execution_options(synchronize_session=False)
    )

    # 必须在这里 flush 一次：ORM 的 unit of work 按依赖排序 DELETE，但 Document 与
    # 这些从表之间没有配置 relationship，排序无从推断。不先落地子表变更，删除
    # source 那一行时可能先于「删除重复参数」执行，直接触发外键约束失败。
    db.flush()


def _migrate_chunks(db: Session, *, target: Document, source: Document) -> None:
    """把 source 的分块改挂到 target，并按 target 现有最大序号整体后移。

    已知取舍：`char_start/char_end` 保持原值，仍指向**被合并文献**的坐标，
    因此合并后的「字符 x–y」不再对应 target 自身的正文偏移。之所以可以接受：
    引用高亮用的是片段自身的 `text` 与片内偏移，自洽且不受影响；
    这两个字段仅作定位参考展示。若将来需要精确回溯全文，应在合并时重切分块。
    """
    rows = list(
        db.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == source.id)
            .order_by(DocumentChunk.chunk_index)
        ).all()
    )
    if not rows:
        return

    # 唯一键是 (document_id, chunk_index)：不后移会与 target 自己的分块撞索引。
    # 按「最大序号 + 1」起排，既保持原有相对顺序，也不会与既有块冲突。
    base = db.scalar(
        select(func.max(DocumentChunk.chunk_index)).where(
            DocumentChunk.document_id == target.id
        )
    )
    offset = (base + 1) if base is not None else 0
    for position, row in enumerate(rows):
        row.document_id = target.id
        row.chunk_index = offset + position


def _absorb(target: Document, source: Document) -> None:
    """把 source 的信息并入 target。"""
    target.tags = normalize_tags(list(target.tags or []) + list(source.tags or []))
    target.tags_text = tags_to_text(target.tags)
    target.keywords = normalize_tags(list(target.keywords or []) + list(source.keywords or []))
    if not target.authors:
        target.authors = list(source.authors or [])
    target.abstract = target.abstract or source.abstract
    target.doi = target.doi or source.doi
    target.url = target.url or source.url
    target.venue = target.venue or source.venue
    target.year = target.year or source.year
    target.is_starred = bool(target.is_starred or source.is_starred)

    # 目标没有原文文件时采用来源文件，并解除来源对该文件的引用（避免被删除）
    if not target.file_key and source.file_key:
        target.file_key = source.file_key
        target.file_name = source.file_name
        target.file_size = source.file_size
        target.file_sha256 = source.file_sha256
        source.file_key = None
    storage.delete(source.file_key)
