"""抽取表单元格的人工修改（B4-2）。

## 一条硬约束：改成什么，状态就变成什么

用户把一格从「资料不足」改成一句有依据的话，这一格**不再是原文抽取的结论**，
而是人补的。所以状态从 `not_reported` 变成 `edited`，并且**保留** `keys`
（原抽取依据）与 `original_text`（改之前是什么）。

反过来，把一格清空 ≠ 「原文未写」：前者是「人判断这里不该有内容」，
后者是「原文确实没写」。两者都显示成空白的话，下一个人分不清该不该再补。

## 为什么改同一格两次不覆盖记录

每次改动追加一笔。第二次改的时候 `old_text` 是上一次的 `new_text` ——
这样「改了什么」是一条链，而不是只剩最后一笔。要复原首次的值，
`original_text` 一直保留在第一笔里。

## 没有改动就不记账

失焦保存的调用频率很高（点一下别的格子就触发一次）。文本相同就**不写记录**，
否则「修改记录 37 条」里 35 条是空点 —— 记录一多，真正那两笔就找不到了。
"""

from __future__ import annotations

import copy
import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.review import Review, ReviewStatus
from app.models.review_edit import ReviewExtractionEdit
from app.models.user import User, UserRole, utcnow
from app.services.review_extract import (
    CELL_CLEARED,
    CELL_EDITED,
    EXTRACTED_STATUSES,
    recount,
)

logger = logging.getLogger(__name__)

#: 单元格文本上限。抽取侧是 300（`review_extract.MAX_CELL_CHARS`）；
#: 人工填写放宽到 500 —— 人可以写得更完整，但仍然不该是一整段小作文。
MAX_EDIT_CHARS = 500

#: 单次读取的修改记录上限。一份综述改到 500 格以上已经失去「对比表」的意义，
#: 这里只是防止无限拉取。
MAX_EDITS = 500


def _table_of(content: dict) -> dict:
    """取抽取表；缺失或不可用时报 422（**不是 404**：表属于内容，不是资源）。"""
    table = content.get("extraction_table")
    if not isinstance(table, dict):
        raise ApiError(
            422,
            "EXTRACTION_TABLE_MISSING",
            "这份综述没有抽取表，无法编辑。它是在抽取表之前生成的，重新生成一份即可",
        )
    if table.get("status") != "ok":
        raise ApiError(
            422,
            "EXTRACTION_TABLE_UNAVAILABLE",
            f"抽取表不可用（{table.get('reason') or '未知原因'}），没有可编辑的单元格",
        )
    return table


def _row_of(table: dict, document_id: uuid.UUID) -> dict:
    wanted = str(document_id)
    for row in table.get("rows") or []:
        if isinstance(row, dict) and str(row.get("document_id")) == wanted:
            return row
    # 不是 404：文献行属于这份综述的内容，行不存在说明请求带错了 id
    raise ApiError(404, "EXTRACTION_ROW_NOT_FOUND", "这份综述里没有该文献的抽取行")


def _cell_of(row: dict, dimension: str) -> dict:
    cells = row.get("cells")
    if not isinstance(cells, dict) or dimension not in cells:
        available = "、".join(cells.keys()) if isinstance(cells, dict) else "（无）"
        raise ApiError(
            404,
            "EXTRACTION_CELL_NOT_FOUND",
            f"「{dimension}」不是这份综述的抽取维度（现有：{available}）",
        )
    cell = cells[dimension]
    return cell if isinstance(cell, dict) else {}


def _status_after(text: str) -> str:
    """改完之后的单元格状态。空 = 人工清空，非空 = 人工填写。"""
    return CELL_EDITED if text != "" else CELL_CLEARED


def update_cell(
    db: Session,
    *,
    review: Review,
    editor: User,
    document_id: uuid.UUID,
    dimension: str,
    text: str,
) -> tuple[dict, dict, int]:
    """改一格。返回 `(新单元格, 重算后的概览, 该综述的修改条数)`。

    `review` 由调用方按可见范围取好（越权已在那一层挡成 404）。
    """
    if review.status != ReviewStatus.completed.value:
        raise ApiError(409, "REVIEW_NOT_EDITABLE", "综述还没生成完（或已失败），不能编辑")

    # 深拷贝：原地改 `review.content` 里的嵌套 dict，SQLAlchemy 的 JSON 列
    # 检测不到变化（它比的是对象身份），commit 会静默不写库。
    content = copy.deepcopy(review.content) if isinstance(review.content, dict) else {}
    table = _table_of(content)
    row = _row_of(table, document_id)
    cell = _cell_of(row, dimension)

    cleaned = text.strip()
    if len(cleaned) > MAX_EDIT_CHARS:
        raise ApiError(
            422,
            "EXTRACTION_TEXT_TOO_LONG",
            f"这一格最多 {MAX_EDIT_CHARS} 字（当前 {len(cleaned)} 字）",
        )

    old_text = str(cell.get("text") or "")
    old_status = str(cell.get("status") or "")
    if cleaned == old_text:
        # 空点：不写记录、不更新库，但仍把当前状态返回去（前端据此收回编辑态）
        return cell, table.get("summary") or recount(table), _count_edits(db, review.id)

    new_status = _status_after(cleaned)
    cell["text"] = cleaned
    cell["status"] = new_status
    cell["edited_at"] = _now_iso()
    cell["edited_by"] = str(editor.id)
    # 首次修改时把原值留在这张表里（后续修改不再覆盖它）
    if old_status in EXTRACTED_STATUSES and "original_text" not in cell:
        cell["original_text"] = old_text
    # `keys` / `invalid_keys` 保留：它们是「原抽取依据」，用户点角标仍要能回原文。
    # 前端把它们标成「原依据」而不是「这句的依据」—— 见 ReviewExtractionTable。

    summary = recount(table)
    content["extraction_table"] = table
    review.content = content

    edit = ReviewExtractionEdit(
        review_id=review.id,
        document_id=document_id,
        document_title=str(row.get("document_title") or "")[:512],
        dimension=dimension,
        old_text=old_text,
        new_text=cleaned,
        old_status=old_status,
        new_status=new_status,
        editor_id=editor.id,
    )
    db.add(edit)
    db.commit()
    db.refresh(review)

    logger.info(
        "抽取格修改 review=%s 文献=%s 维度=%s %s→%s",
        review.id,
        document_id,
        dimension,
        old_status,
        new_status,
    )
    return cell, summary, _count_edits(db, review.id)


def _count_edits(db: Session, review_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(ReviewExtractionEdit)
            .where(ReviewExtractionEdit.review_id == review_id)
        )
        or 0
    )


def list_edits(db: Session, *, review_id: uuid.UUID, limit: int = 100) -> list[ReviewExtractionEdit]:
    """按时间**倒序**返回修改记录（最近的在最上面）。"""
    return list(
        db.scalars(
            select(ReviewExtractionEdit)
            .where(ReviewExtractionEdit.review_id == review_id)
            .order_by(ReviewExtractionEdit.created_at.desc(), ReviewExtractionEdit.id.desc())
            .limit(min(limit, MAX_EDITS))
        ).all()
    )


def count_edits(db: Session, review_id: uuid.UUID) -> int:
    return _count_edits(db, review_id)


def _now_iso() -> str:
    """ISO 字符串写进 JSON：`reviews.content` 是 JSON 列，datetime 存不进去。"""
    return utcnow().isoformat()


# ---------------------------------------------------------------------------
# 章节正文的人工修改（B4-5）
# ---------------------------------------------------------------------------
#
# 与上面「抽取表格子」是同一类操作：改 `reviews.content` 里的一个局部，
# 用乐观锁防两端覆盖，改完把**受影响的统计**重算一遍。放在同一个模块里，
# 是因为两者的并发语义、状态校验、失败码都该一致 —— 拆开迟早出现
# 「格子有乐观锁、章节没有」这种不对称。

#: 单节正文上限。分节生成时提示词要求 1200 字，这里留 20 倍余量：
#: 人工可以把两节并成一节，但不该往一节里塞一篇论文。
MAX_SECTION_CHARS = 20000


def _sections_of(content: dict) -> list:
    sections = content.get("sections")
    if not isinstance(sections, list):
        raise ApiError(422, "REVIEW_NO_SECTIONS", "这份综述没有章节内容，无法编辑")
    return sections


def _citation_registry(content: dict) -> dict[str, dict]:
    """从已存的 `citations` 列表还原「引用键 → 溯源信息」。

    ## 为什么不用重新查库

    `citations` 是生成时写下的**快照**（含 snippet / 文档标题 / 字符区间）。
    校验只需要「这个 key 是否存在、它属于哪篇」，快照足够；
    重查一遍文献库反而会引入「文献被删了所以校验失败」这种与编辑无关的噪音。
    """
    registry: dict[str, dict] = {}
    for item in content.get("citations") or []:
        if isinstance(item, dict) and item.get("key"):
            registry[str(item["key"])] = item
    return registry


def _recheck(content: dict) -> tuple[dict, dict]:
    """重算引用校验与论断审计，返回 `(citation_check, claim_audit)`。

    ## 为什么改一个字也要重算

    可溯源率的分母是「正文里出现了多少处引用」。用户删掉一段带 `[K3]` 的句子后，
    分母变小 —— 不重算的话，界面上的「可溯源率 100%」统计的是一份**已经不存在的**
    文本。这类数字错了不会报错，只会让人拿着错的比例去跟导师汇报。

    论断审计同理：删掉一句没引用的句子，`orphan_sentences` 应该变少。
    """
    from app.services import review as review_service

    registry = _citation_registry(content)
    # **只交给它「读者会看到的正文」**：章节 + 研究空白。
    #
    # `validate_citations` 会把整个 dict 拍平成文本再数 `[K#]`。而 `content` 里
    # 还挂着 `extraction_table`（B4-1）—— 单元格里也有 `[K3]` 这类标记，
    # 一起数进去分母凭空翻倍（实测 61 → 104），可溯源率照样 1.0，
    # **数字错了但看起来完全正常**。
    #
    # 反过来，`research_gaps` 必须算：它们是界面上「研究空白」那一段文字，
    # 也带引用标记。漏掉会让重算结果比生成时少（实测 61 → 57），
    # 用户看到「改一个字，总引用从 61 变 57」会以为系统丢东西了。
    report = review_service.validate_citations(
        {
            "sections": content.get("sections") or [],
            "research_gaps": content.get("research_gaps") or [],
        },
        registry,
    )
    full_text = "\n".join(
        f"{str(item.get('heading') or '')}\n{str(item.get('content') or '')}"
        for item in (content.get("sections") or [])
        if isinstance(item, dict)
    )
    claim = review_service.audit_answer(full_text, registry)
    return report.as_dict(), claim.as_dict()


def _allowed_keys_for_section(section: dict, content: dict) -> set[str]:
    """这一节「本来可以引用」的编号集合。

    来源两处：`used_documents` 里记的文献 + 抽取表里该行文献。
    拿它判断用户改完之后有没有引入越界编号 —— 与生成时的口径一致
    （生成时每节只拿到自己那几篇的编号）。
    """
    allowed: set[str] = set()
    registry = _citation_registry(content)
    documents = {str(item.get("document_id") or "") for item in section.get("used_documents") or []}
    table = content.get("extraction_table")
    row_pool = section.get("row_pool")
    if isinstance(table, dict) and isinstance(row_pool, list):
        rows = table.get("rows") or []
        for number in row_pool:
            if isinstance(number, int) and 1 <= number <= len(rows):
                row = rows[number - 1]
                if isinstance(row, dict):
                    documents.add(str(row.get("document_id") or ""))
    for key, meta in registry.items():
        if str(meta.get("document_id") or "") in documents:
            allowed.add(key)
    return allowed


def update_section(
    db: Session,
    *,
    review: Review,
    editor: User,
    index: int,
    content: str,
    expected_revision: int | None = None,
) -> dict:
    """改一节正文。返回更新后的那一节（含新的 `revision` 与校验结果摘要）。

    ## 乐观锁的意义

    两个标签页打开同一份综述、各改一节：
    - 改**不同**节：服务端每次从库里重读内容再改，不会互相覆盖，无需锁；
    - 改**同一**节：后保存的那份会静默盖掉前一份，而两边界面上都显示「已保存」。
      `revision` 就是为了拦这一种 —— 409 让前端提示「这一节已被改过，刷新再看」。

    ## 为什么不做「自动合并」

    正文是自然语言，行级 diff 合并没有意义（两句话改在同一行、语义完全不同）。
    冲突时让人自己选，比机器猜一遍更省事，也不会把两段话缝成一句读不通的。
    """
    if review.status != ReviewStatus.completed.value:
        raise ApiError(409, "REVIEW_NOT_EDITABLE", "综述还没生成完（或已失败），不能编辑")

    text = (content or "").strip()
    if text == "":
        # 空章节不是「清空」，是「这一节没了」。要么删节（另一个动作），要么写字。
        raise ApiError(422, "SECTION_EMPTY", "章节正文不能为空；如果这一节不该存在，请删掉它")
    if len(text) > MAX_SECTION_CHARS:
        raise ApiError(
            422,
            "SECTION_TOO_LONG",
            f"单节最多 {MAX_SECTION_CHARS} 字（当前 {len(text)} 字）",
        )

    # 深拷贝：原地改 JSON 列里的嵌套 dict，SQLAlchemy 检测不到变化（比的是对象身份）
    payload = copy.deepcopy(review.content) if isinstance(review.content, dict) else {}
    sections = _sections_of(payload)
    if index < 0 or index >= len(sections):
        raise ApiError(
            404,
            "SECTION_NOT_FOUND",
            f"这份综述只有 {len(sections)} 节（序号从 0 开始），没有第 {index} 节",
        )
    section = sections[index]
    if not isinstance(section, dict):
        raise ApiError(500, "SECTION_INVALID", "这一节的数据结构异常，属于实现缺陷，请反馈")

    current_revision = int(section.get("revision") or 1)
    if expected_revision is not None and expected_revision != current_revision:
        raise ApiError(
            409,
            "SECTION_REVISION_CONFLICT",
            "这一节已被改过，请刷新后再保存（否则会覆盖别人的修改）",
            {"current_revision": current_revision, "expected": expected_revision},
        )

    from app.services import review as review_service

    # 整篇版本号也要 +1（B4-7）：否则「A 用节级改了一节、B 用整篇保存覆盖」
    # 这种交叉会被放过 —— 整篇那把锁看不到节级改动
    from app.services.review_document import document_revision

    payload["doc_revision"] = document_revision(payload) + 1

    section["content"] = text
    section["revision"] = current_revision + 1
    section["edited_at"] = utcnow().isoformat()
    section["edited_by"] = str(editor.id)
    # 引用键从新正文重新抽：用户可能删掉/补上引用，旧列表必须跟着变
    section["citations"] = sorted(
        set(review_service.CITATION_RE.findall(text)), key=lambda item: int(item[1:])
    )
    allowed = _allowed_keys_for_section(section, payload)
    section["out_of_scope_keys"] = sorted(
        {key for key in section["citations"] if key not in allowed},
        key=lambda item: int(item[1:]),
    ) if allowed else []

    check, claim = _recheck(payload)
    payload["citation_check"] = check
    payload["claim_audit"] = claim
    review.content = payload
    review.citation_total = int(check.get("total_citations") or 0)
    review.citation_traceable = int(check.get("traceable_citations") or 0)
    review.traceable_rate = check.get("traceable_rate")
    db.commit()
    db.refresh(review)

    logger.info(
        "综述章节保存 review=%s index=%s rev=%s→%s 字数=%s",
        review.id,
        index,
        current_revision,
        section["revision"],
        len(text),
    )
    return section


# ---------------- 从摘录追加（A2，2026-12-09） ----------------

#: 追加一段摘录时用的分隔符。用「；」而不是换行 ——
#: 抽取表的一格在界面上是**一段连续文字**（换行会被 cell 样式吃掉），
#: 而多个摘录拼在一格里要能看出是并列关系。
APPEND_SEPARATOR = "；"


def append_excerpt(
    db: Session,
    *,
    review: Review,
    editor: User,
    document_id: uuid.UUID,
    dimension: str,
    excerpt: str,
    note_id: uuid.UUID | None = None,
) -> tuple[dict, dict, int]:
    """把一段摘录**追加**到抽取表的某一格，返回 `(单元格, 概览, 修改条数)`。

    ## 为什么是"追加"而不是"覆盖"

    抽取表的格子一开始是模型抽的（`status="ok"`）。用户读原文时发现自己摘的
    那句话正好该进这一格 —— 他的意图是**补一条**，不是抹掉模型抽的内容。

    如果复用 `update_cell` 的覆盖语义，用户点一下「加入综述」就会把模型抽的
    三行结论替换成他那一句话。**这是数据丢失，且不易察觉**（表面看是"更新了"）。

    ## 与 `update_cell` 的关系

    校验、状态推导、审计、概览重算全部复用 `update_cell` —— 这里只负责
    拼出「原文本 + 分隔符 + 新摘录」这个字符串。这样两条写入路径的口径
    （长度上限、空值判定、`cleared` 语义）永远一致。

    ## 重复追加的处理

    同一段摘录重复点两次会得到「A；A」。这里**去重**：如果新摘录已经是
    现有文本的一部分，直接返回当前状态、不写库、不计修改条数。
    否则用户手滑点两下就会在表里留下重复句，而表是给别人看的。
    """
    content = review.content if isinstance(review.content, dict) else {}
    table = _table_of(content)
    row = _row_of(table, document_id)
    cell = _cell_of(row, dimension)

    current = str(cell.get("text") or "").strip()
    incoming = excerpt.strip()
    if incoming == "":
        raise ApiError(422, "EXCERPT_EMPTY", "这段摘录是空的，没有可加入的内容")

    # 幂等：已经在里面了就不再拼一次
    if incoming in current:
        summary = table.get("summary") or recount(table)
        return cell, summary, count_edits(db, review.id)

    merged = incoming if current == "" else f"{current}{APPEND_SEPARATOR}{incoming}"

    if len(merged) > MAX_EDIT_CHARS:
        raise ApiError(
            422,
            "EXTRACTION_TEXT_TOO_LONG",
            (
                f"这一格加入后会有 {len(merged)} 字，超过上限 {MAX_EDIT_CHARS} 字。"
                "先在综述页把这一格内容精简一下，或换一个维度。"
            ),
        )

    return update_cell(
        db,
        review=review,
        editor=editor,
        document_id=document_id,
        dimension=dimension,
        text=merged,
    )


def list_targets(
    db: Session, *, viewer: "User", document_id: uuid.UUID
) -> list[dict]:
    """这篇文献能投进哪些综述的哪些维度（A2）。

    ## 只列「这篇文献确实在表里」的综述

    不在表里的投进去要新建一行，而这一行的其它格子全空 ——
    抽取表的价值是横向对比，一行只有一格有内容等于没有。

    ## 三个必须过滤掉的情况

    1. **综述还没生成完**（`status != completed`）：`content` 里可能还没有表，
       投进去会 500（`_row_of` 找不到行）
    2. **没有可用抽取表**（`status != "ok"`）：老综述可能是在抽取表功能之前生成的，
       表是 `unavailable`，没有格子可投
    3. **文献不在 `doc_ids` 里**：即使表里有同名行也不投 —— 那是别的文献的行

    第 3 条看着多余（行是按 document_id 匹配的），但实际有用：
    用户可能在综述生成后把文献从 `doc_ids` 里删了，而 `content` 里的行还在。
    这时投进去会让"综述引用的文献"和"表里的行"对不上。
    """
    # 可见范围必须与 `_get_review` **完全一致**，否则会出现
    # 「admin 能打开这份综述、能改它的格子，却看不到它可以投」这种半通不通。
    #
    # `_get_review` 的规则是 `is_owner or is_admin`（`Review` 模型没有
    # visibility 列，综述不共享）。这里照抄，不做第二套判断。
    #
    # 2026-12-09 实测踩到：第一版只判 owner，admin 查 targets 得空列表，
    # 但同一份综述用 PATCH 改格子却能成功 —— 与 B9-15 那个
    # 「详情能开、来源链 404」是同一类错位。
    # 2026-12-21（全面检查 P3-8）：先只取轻列（id + doc_ids）筛出「这篇文献在
    # doc_ids 里」的综述，再对候选者取 content（抽取表）。原来是把该用户全部
    # 已生成综述的 content 大 JSON 一次性读进内存、再逐条跳过 —— 综述一多就线性变慢。
    base = select(Review.id, Review.doc_ids).where(
        Review.status == ReviewStatus.completed.value
    )
    if viewer.role != UserRole.admin.value:
        base = base.where(Review.owner_id == viewer.id)
    wanted = str(document_id)
    wanted_norm = wanted.replace("-", "")
    candidate_ids: list = []
    for review_id, doc_ids_raw in db.execute(
        base.order_by(Review.created_at.desc())
    ).all():
        # `doc_ids` 用字符串比较：库里的 UUID 形态与前端传来的可能是
        # 带连字符 / 不带的两种写法，统一归一化后再比。
        doc_ids = {str(x).replace("-", "") for x in (doc_ids_raw or [])}
        if wanted_norm in doc_ids:
            candidate_ids.append(review_id)
    if not candidate_ids:
        return []
    reviews_by_id = {
        review.id: review
        for review in db.scalars(
            select(Review).where(Review.id.in_(candidate_ids))
        ).all()
    }
    out: list[dict] = []
    # 按 created_at 倒序（candidate_ids 的顺序）输出，与改前一致
    for review_id in candidate_ids:
        review = reviews_by_id.get(review_id)
        if review is None:
            continue
        content = review.content if isinstance(review.content, dict) else {}
        table = content.get("extraction_table")
        if not isinstance(table, dict) or table.get("status") != "ok":
            continue

        # `doc_ids` 用字符串比较：库里的 UUID 形态与前端传来的可能是
        # 带连字符 / 不带的两种写法，统一归一化后再比。
        doc_ids = {str(x).replace("-", "") for x in (review.doc_ids or [])}
        if wanted.replace("-", "") not in doc_ids:
            continue

        rows = table.get("rows")
        if not isinstance(rows, list):
            continue
        target_row = None
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("document_id") or "").replace("-", "") == wanted.replace("-", ""):
                target_row = row
                break
        if target_row is None:
            continue

        dimensions = [str(d) for d in (table.get("dimensions") or [])]
        if not dimensions:
            continue

        cells = target_row.get("cells")
        cells = cells if isinstance(cells, dict) else {}
        chars = {
            d: len(str((cells.get(d) or {}).get("text") or ""))
            for d in dimensions
        }

        out.append(
            {
                "review_id": review.id,
                "review_title": review.title,
                "document_title": str(target_row.get("document_title") or review.title),
                "dimensions": dimensions,
                "dimension_chars": chars,
            }
        )
    return out
