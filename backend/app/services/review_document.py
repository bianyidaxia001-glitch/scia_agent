"""综述整篇编辑（B4-7）。

## 为什么要有「整篇」这一层

B4-5 只开放了**一节正文**。真实写作里剩下的东西一件都改不了：

| 想改什么 | B4-5 之后 |
|---|---|
| 章节标题（「研究背景与问题」→「1 引言」） | 不能 |
| 综述标题 | 不能 |
| 研究空白 / 时间线 | 不能 |
| 加一节「结论」（模型固定五节，永远没有结论） | 不能 |
| 删掉一节（跨领域跑偏的那节） | 不能 |

「生成后一个字改不了」正是这个产品最核心的缺陷，只做分节等于只修了一半。
B4-7 把**读者可见的文本全部**变成可编辑：标题、每节标题与正文、研究空白、
时间线，以及节本身的增删与重排。

## 乐观锁：整篇一个版本号

`content.doc_revision`（缺省 1）。保存时回传，服务端比对，不一致 → 409。

**为什么不用每节一个 revision（B4-5 那套）**：整篇保存会增删节，下标会整体错位。
用节级版本号就得给每节一个稳定 id、再维护「删中间一节之后谁是谁」的映射 ——
多出来的复杂度换不到任何东西，因为整篇编辑的语义本来就是
「用我看到的这一整篇，覆盖服务端那一整篇」，一个版本号恰好表达这件事。

节级端点（B4-5）保留它自己的 `section.revision`，同时也 bump `doc_revision`
—— 否则「A 用节级改了一节、B 用整篇保存覆盖」这种交叉会被放过。

## 节的身份：靠 `old_index`，不靠 id

前端进入编辑时记住每节原来的下标，保存时回传 `old_index`：

- `old_index = 3` → 这就是原来第 4 节，**继承它的 `used_documents` / `row_pool`**；
- `old_index = null` → 人工新加的一节，没有表格依据（`used_documents: []`）。

为什么不给节加 uuid：`reviews.content` 是 JSON 列，历史数据里没有 id，
要么写一次迁移补齐、要么每次读都生成（不稳定）。而 `old_index` 的正确性
由 `doc_revision` 保证 —— 版本没变，下标就还是那些下标。

**删节也不会串走依据**：删掉第 1 节后，原第 2 节仍带着 `old_index: 2`，
服务端按它取元数据，不会误拿第 1 节的。

## 快照：整篇保存前留一版

见 `models/review_version.py`。要点：整篇保存与回滚前各建一版，
节级保存不建（高频小改会把「重写前那一版」挤出去），保留最近 `MAX_VERSIONS` 版。
"""

from __future__ import annotations

import copy
import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.review import Review, ReviewStatus
from app.models.review_version import ReviewVersion
from app.models.user import User, utcnow
from app.services import review_edit

logger = logging.getLogger(__name__)

#: 每份综述保留多少个快照版本。改写一千字大约保存 5~8 次，
#: 20 版足够覆盖「今天上午那版还没问题」，再多也没人翻。
MAX_VERSIONS = 20

#: 标题上限，与 `reviews.title` 列宽一致
MAX_TITLE_CHARS = 256

#: 章节标题上限。列表里放得下的长度，也够写「3.2 孔隙形成机制」
MAX_HEADING_CHARS = 200

#: 整篇正文总字数上限。单节上限沿用 `review_edit.MAX_SECTION_CHARS`，
#: 总量另设一道：有人会一次贴十几节进来，那不是编辑综述。
MAX_TOTAL_CHARS = 100_000

#: 研究空白 / 时间线的条数上限
MAX_GAPS = 30
MAX_TIMELINE = 50

SNAPSHOT_MANUAL = "manual_save"
SNAPSHOT_RESTORE = "restore"


def document_revision(content: dict | None) -> int:
    """整篇版本号。老数据没有这个键 → 1（与节级 `revision` 同一兜底口径）。"""
    if not isinstance(content, dict):
        return 1
    try:
        value = int(content.get("doc_revision") or 1)
    except (TypeError, ValueError):
        return 1
    return max(1, value)


def bump_document_revision(content: dict) -> int:
    """把 `doc_revision` 加一并返回新值。**原地改 dict** —— 调用方已经拿着副本。"""
    next_value = document_revision(content) + 1
    content["doc_revision"] = next_value
    return next_value


def _sections_of(content: dict) -> list[dict]:
    sections = content.get("sections")
    if not isinstance(sections, list):
        return []
    return [item for item in sections if isinstance(item, dict)]


def snapshot(
    db: Session,
    *,
    review: Review,
    editor: User | None,
    reason: str = SNAPSHOT_MANUAL,
) -> ReviewVersion:
    """把当前 `title` + `content` 存成一版。返回新建的快照（已 flush，未提交）。"""
    version = ReviewVersion(
        review_id=review.id,
        title=str(review.title or ""),
        # 深拷贝：JSON 列里放同一个 dict 的引用，后续原地改会把「历史」一起改掉
        content=copy.deepcopy(review.content) if isinstance(review.content, dict) else {},
        reason=reason,
        editor_id=editor.id if editor is not None else None,
    )
    db.add(version)
    db.flush()
    prune_versions(db, review.id)
    return version


def prune_versions(db: Session, review_id: uuid.UUID) -> int:
    """只保留最新 `MAX_VERSIONS` 版，返回删掉的条数。

    按 `created_at` 倒序取第 `MAX_VERSIONS` 条之后的 id。
    不用 `created_at < 第 N 条的时间`：同一秒内建两版时那个比较会把两条都留下或都删掉。
    """
    rows = db.execute(
        select(ReviewVersion.id)
        .where(ReviewVersion.review_id == review_id)
        .order_by(ReviewVersion.created_at.desc(), ReviewVersion.id.desc())
        .offset(MAX_VERSIONS)
    ).scalars().all()
    if not rows:
        return 0
    for version_id in rows:
        stale = db.get(ReviewVersion, version_id)
        if stale is not None:
            db.delete(stale)
    db.flush()
    return len(rows)


def _clean_sections(
    payload: dict,
    incoming: list,
) -> list[dict]:
    """按 `old_index` 合并出新的 sections 数组。

    - 保留旧节的「不可编辑」字段（依据表行、可用行池、key 等）；
    - 章节标题与正文用新的；
    - `citations` 从新正文重抽，`out_of_scope_keys` 按本节的依据范围重判；
    - `revision` 加一（节级乐观锁仍按节走，给 B4-5 用）。
    """
    from app.services import review as review_service

    old = _sections_of(payload)
    used_indexes: set[int] = set()
    result: list[dict] = []

    for item in incoming:
        heading = str(getattr(item, "heading", "") or "").strip()
        body = str(getattr(item, "content", "") or "").strip()
        old_index = getattr(item, "old_index", None)

        if heading == "":
            raise ApiError(422, "SECTION_HEADING_EMPTY", "章节标题不能为空")
        if len(heading) > MAX_HEADING_CHARS:
            raise ApiError(
                422,
                "SECTION_HEADING_TOO_LONG",
                f"章节标题最多 {MAX_HEADING_CHARS} 字（「{heading[:12]}…」有 {len(heading)} 字）",
            )
        if body == "":
            # 空节没有意义，且会让「研究空白」这类列表从正文里消失得无声无息
            raise ApiError(
                422,
                "SECTION_EMPTY",
                f"「{heading}」的正文不能为空；不需要这一节就删掉它",
            )
        if len(body) > review_edit.MAX_SECTION_CHARS:
            raise ApiError(
                422,
                "SECTION_TOO_LONG",
                f"「{heading}」有 {len(body)} 字，单节最多 {review_edit.MAX_SECTION_CHARS} 字",
            )

        if old_index is None:
            # 人工新增：没有表格依据，也没有可引用的行
            result.append(
                {
                    "heading": heading,
                    "content": body,
                    "citations": _citations_of(body),
                    "used_documents": [],
                    "out_of_scope_keys": [],
                    "row_pool": [],
                    "revision": 1,
                    "added_by_user": True,
                }
            )
            continue

        if not isinstance(old_index, int) or old_index < 0 or old_index >= len(old):
            raise ApiError(
                404,
                "SECTION_NOT_FOUND",
                f"这份综述只有 {len(old)} 节（序号从 0 开始），没有第 {old_index} 节",
            )
        if old_index in used_indexes:
            # 两节都自称「原来第 2 节」→ 依据会被复制一份，且必然有一节是错的
            raise ApiError(
                422,
                "SECTION_DUPLICATED",
                f"有两节都指向原来的第 {old_index + 1} 节，请刷新后重试",
            )
        used_indexes.add(old_index)

        source = old[old_index]
        merged = copy.deepcopy(source)
        merged["heading"] = heading
        merged["content"] = body
        merged["citations"] = _citations_of(body)
        merged["revision"] = int(source.get("revision") or 1) + 1
        merged["edited_at"] = utcnow().isoformat()
        allowed = review_edit._allowed_keys_for_section(merged, payload)
        merged["out_of_scope_keys"] = (
            [key for key in merged["citations"] if key not in allowed] if allowed else []
        )
        result.append(merged)

    if not result:
        raise ApiError(422, "REVIEW_NO_SECTIONS", "综述至少要保留一节")
    return result


def _citations_of(text: str) -> list[str]:
    """从正文重抽引用键，按序号排序（与 B4-5 同一口径）。"""
    from app.services import review as review_service

    return sorted(set(review_service.CITATION_RE.findall(text)), key=lambda item: int(item[1:]))


def _clean_gaps(incoming: list | None, fallback: list) -> list[str]:
    if incoming is None:
        return [str(item) for item in fallback]
    result: list[str] = []
    for item in incoming:
        text = str(item or "").strip()
        if text:
            result.append(text)
    if len(result) > MAX_GAPS:
        raise ApiError(422, "GAPS_TOO_MANY", f"研究空白最多 {MAX_GAPS} 条")
    return result


def _clean_timeline(incoming: list | None, fallback: list) -> list[dict]:
    if incoming is None:
        return [item for item in fallback if isinstance(item, dict)]
    result: list[dict] = []
    for item in incoming:
        event = str(getattr(item, "event", "") or "").strip()
        if not event:
            continue
        year = getattr(item, "year", None)
        if year is not None:
            try:
                year = int(year)
            except (TypeError, ValueError):
                raise ApiError(422, "TIMELINE_YEAR_INVALID", f"年份必须是数字（收到「{year}」）") from None
            if year < 1900 or year > 2200:
                # 1900 前没有现代科研文献；2200 之后基本是手滑
                raise ApiError(422, "TIMELINE_YEAR_INVALID", f"年份 {year} 超出合理范围（1900–2200）")
        result.append({"year": year, "event": event})
    if len(result) > MAX_TIMELINE:
        raise ApiError(422, "TIMELINE_TOO_MANY", f"时间线最多 {MAX_TIMELINE} 条")
    return result


def update_document(
    db: Session,
    *,
    review: Review,
    editor: User,
    title: str | None,
    sections: list,
    research_gaps: list | None = None,
    timeline: list | None = None,
    expected_revision: int | None = None,
) -> dict:
    """整篇保存。返回更新后的 `content`（含新的 `doc_revision`）。

    顺序上有一件事必须注意：**快照要在覆盖之前**。写反了就是把新内容存成历史，
    用户点「回滚」会回到刚刚那一版 —— 看起来像回滚没生效。
    """
    if review.status != ReviewStatus.completed.value:
        raise ApiError(409, "REVIEW_NOT_EDITABLE", "综述还没生成完（或已失败），不能编辑")

    payload = copy.deepcopy(review.content) if isinstance(review.content, dict) else {}
    current_revision = document_revision(payload)
    if expected_revision is not None and int(expected_revision) != current_revision:
        raise ApiError(
            409,
            "DOCUMENT_REVISION_CONFLICT",
            "这份综述已被改过，请刷新后再保存（否则会覆盖别人的修改）",
            {"current_revision": current_revision, "expected": int(expected_revision)},
        )

    new_title = str(title if title is not None else review.title or "").strip()
    if new_title == "":
        raise ApiError(422, "REVIEW_TITLE_EMPTY", "标题不能为空")
    if len(new_title) > MAX_TITLE_CHARS:
        raise ApiError(422, "REVIEW_TITLE_TOO_LONG", f"标题最多 {MAX_TITLE_CHARS} 字")

    new_sections = _clean_sections(payload, sections)
    total = sum(len(str(item.get("content") or "")) for item in new_sections)
    if total > MAX_TOTAL_CHARS:
        raise ApiError(
            422,
            "REVIEW_TOO_LONG",
            f"整篇共 {total} 字，上限 {MAX_TOTAL_CHARS} 字。综述不该是一本书",
        )

    payload["sections"] = new_sections
    payload["research_gaps"] = _clean_gaps(research_gaps, payload.get("research_gaps") or [])
    payload["timeline"] = _clean_timeline(timeline, payload.get("timeline") or [])

    # 覆盖之前先留一版。此时 review.title / review.content 还是旧值。
    snapshot(db, review=review, editor=editor, reason=SNAPSHOT_MANUAL)

    payload["doc_revision"] = current_revision + 1
    check, claim = review_edit._recheck(payload)
    payload["citation_check"] = check
    payload["claim_audit"] = claim

    review.title = new_title
    review.content = payload
    review.citation_total = int(check.get("total_citations") or 0)
    review.citation_traceable = int(check.get("traceable_citations") or 0)
    review.traceable_rate = check.get("traceable_rate")
    db.commit()
    db.refresh(review)

    logger.info(
        "综述整篇保存 review=%s 版本=%s→%s 节数=%s 总字数=%s",
        review.id,
        current_revision,
        payload["doc_revision"],
        len(new_sections),
        total,
    )
    return payload


def list_versions(db: Session, review: Review, *, limit: int = MAX_VERSIONS) -> list[dict]:
    """版本历史（新→旧）。只给概要，不带整篇 content —— 列表页不需要几 MB 的 JSON。"""
    rows = db.execute(
        select(ReviewVersion)
        .where(ReviewVersion.review_id == review.id)
        .order_by(ReviewVersion.created_at.desc(), ReviewVersion.id.desc())
        .limit(limit)
    ).scalars().all()

    result: list[dict] = []
    for row in rows:
        content = row.content if isinstance(row.content, dict) else {}
        sections = _sections_of(content)
        result.append(
            {
                "id": row.id,
                "title": row.title,
                "reason": row.reason,
                "section_count": len(sections),
                "chars": sum(len(str(item.get("content") or "")) for item in sections),
                "revision": document_revision(content),
                "created_at": row.created_at,
            }
        )
    return result


def restore_version(
    db: Session,
    *,
    review: Review,
    editor: User,
    version_id: uuid.UUID,
) -> dict:
    """回滚到某一版。**回滚前先把当前状态也存一版** —— 回滚本身也可能是误操作。"""
    if review.status != ReviewStatus.completed.value:
        raise ApiError(409, "REVIEW_NOT_EDITABLE", "综述还没生成完（或已失败），不能编辑")

    version = db.get(ReviewVersion, version_id)
    if version is None or version.review_id != review.id:
        raise ApiError(404, "REVIEW_VERSION_NOT_FOUND", "这一版历史不存在")

    target = copy.deepcopy(version.content) if isinstance(version.content, dict) else {}
    if not _sections_of(target):
        raise ApiError(422, "REVIEW_VERSION_EMPTY", "这一版没有正文，无法回滚到它")

    snapshot(db, review=review, editor=editor, reason=SNAPSHOT_RESTORE)

    payload = target
    payload["doc_revision"] = document_revision(review.content) + 1
    check, claim = review_edit._recheck(payload)
    payload["citation_check"] = check
    payload["claim_audit"] = claim

    review.title = str(version.title or review.title or "")
    review.content = payload
    review.citation_total = int(check.get("total_citations") or 0)
    review.citation_traceable = int(check.get("traceable_citations") or 0)
    review.traceable_rate = check.get("traceable_rate")
    db.commit()
    db.refresh(review)

    logger.info("综述回滚 review=%s 到版本=%s", review.id, version_id)
    return payload


def count_versions(db: Session, review_id: uuid.UUID) -> int:
    return int(
        db.execute(
            select(func.count()).select_from(ReviewVersion).where(ReviewVersion.review_id == review_id)
        ).scalar_one()
    )
