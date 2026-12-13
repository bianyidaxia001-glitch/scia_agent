"""机构生命周期：导出与删除闭环（M3-3，2026-12-13）。

## 为什么需要这个模块

「卖给第二所学校」意味着**一所学校也会退出**。退出时有两个必须能答的问题：

1. 「我的数据能拿走吗？」 —— 学校自己的文献、笔记、方案、综述，不能锁在别人系统里
2. 「我的数据删干净了吗？」 —— 退出后不能还留着痕迹，这是采购与合规的硬要求

没有这两个答案，采购方会认为「进来就出不去了」，这比功能少更劝退。

## 两条硬设计（都是为了「不漏」）

### 一、删除顺序、涉及表，全部从 `Base.metadata` 现算，不手写清单

60 张表、95 个外键。手写删除清单的做法一定会漏 —— 加一张新表时没人会记得
回来补一行，而漏掉的表现是**孤儿数据**：检索因为 `INNER JOIN` 不会命中它们，
于是既不报错也不可见，只是表无限膨胀。这与 `delete_document` 的 docstring
里记的是同一类问题，只是范围从「一篇文献」放大到「一个机构」。

所以这里的做法是：
- 每次调用现读 `Base.metadata.sorted_tables`（SQLAlchemy 已按外键排好拓扑序）
- **倒序**遍历（子表先删），每张表按「owner 列命中 / 外键命中已删集合」判断
- 删完做一次**孤儿复扫**：任何表如果还残留指向已删行的外键，直接报出来

加新表不需要改这个文件 —— 只要新表有 owner 列或外键，它自动被覆盖。
**唯一覆盖不到的是「既无 owner 列、又无外键」的表**，那种表必须显式登记在
`UNREACHABLE_TABLES` 里并写清为什么不删（现在是 3 张，见该常量）。

### 二、备份文件写成功之后才允许删

`purge_org` 的第一步是把整份数据导出成 JSON 写到
`data/backups/org-{slug}-{时间戳}.json`。**写失败就抛异常，一行都不删。**

理由：删除是不可逆操作，而「我以为备份过了」是最危险的状态。
备份文件留在磁盘上，任何人可以人工核对或重新导入。

## 刻意不删的两类

| 表 | 为什么不删 |
|---|---|
| `audit_logs` | 审计日志的价值在于**记录了删除这件事本身**。删掉它等于「删了痕迹」。它不含业务数据（只有动作、目标 id、邮箱），保留不构成隐私风险 |
| `graph_entities` / `graph_relations` | 按 `subject` 存，跨机构混在同一张图里，**无法按机构拆分**。这是 M1 的图谱构建方式决定的（见 `已知限制.md` §2.9）。删除机构后这些实体仍在，但检索与图谱接口都按可见性过滤，不会展示给其他机构 |

`runtime_overrides` 是系统级配置（不是用户数据），`organizations` 本身在最后单独删。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import Table, delete, func, inspect, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.db.session import Base
from app.models.document import Document
from app.models.organization import Organization
from app.models.user import User, UserRole, utcnow

#: 视为「行归属某个用户」的列名。**新表用别的名字时要加进来**，
#: 否则那张表的行会被判成「无归属」而漏删（孤儿复扫会报出来，不会静默）。
OWNER_COLUMNS: tuple[str, ...] = (
    "owner_id",
    "user_id",
    "created_by",
    "triggered_by",
    "uploaded_by",
    "uploader_id",
    "editor_id",
    "actor_id",
    # `mentor_feedback.mentor_id`：导师给学生写的反馈挂在导师身上。
    # 2026-12-13 漏过这一个 —— `assert_reachable_tables_registered()` 当场报出来，
    # 否则那 8 条反馈会变成孤儿（孤儿复扫也会抓到，但那时已经删了一半）。
    "mentor_id",
)

#: 既无 owner 列、又无外键可追溯的表 —— 必须在这里显式登记，写清为什么不删。
#: `_assert_no_unreachable_tables` 会核对：metadata 里出现了新表却没登记，直接报错。
UNREACHABLE_TABLES: dict[str, str] = {
    "audit_logs": (
        "刻意保留：审计日志的价值在于记录了「删除」这件事本身。"
        "它只有动作、目标 id、邮箱，不含业务数据。"
    ),
    "graph_entities": (
        "无法按机构拆分：按 subject 存，两所学校的实体混在同一张图里"
        "（M1 的构建方式决定，见已知限制 §2.9）。检索与图谱接口仍按可见性过滤。"
    ),
    "graph_relations": "同上，与 graph_entities 一起构成一张跨机构的图。",
    "organizations": "机构本身由 purge_org 在最后一步单独删除。",
    "runtime_overrides": "系统级配置，不是用户数据。",
}

#: 这些表即便有 owner 列也**不按 owner 删**（与 UNREACHABLE_TABLES 区别：
#: 它们会被删，但删的时机/条件不同）。
DEFERRED_TABLES: tuple[str, ...] = ("users",)

#: 备份子目录，挂在 storage 目录下。
#:
#: 为什么不放 `data/`：`data/scia_demo.sqlite3` 是 git 跟踪的演示库，
#: 而备份文件是运行产物 —— 同一个目录里混着「该提交」和「绝不该提交」两类文件，
#: 早晚会有人 `git add data/` 把它们一起带上（`.gitignore` 挡不住已跟踪目录下的新文件，
#: 只有显式规则才挡得住）。
#:
#: storage 目录本身已是持久化写入点（docker-compose 必定挂卷），
#: 备份放这里在部署形态下天然不会丢。
BACKUP_SUBDIR = "purge-backups"

#: 派生列，导出时排除。它们能从别的列重算，带上只会让备份文件膨胀且难以人工核对：
#: - `text_search`：分词后的全文检索列（`document_chunks` 里 4753 行都有一份）
#: - `tags_text` / `keywords_text` / `authors_text`：由 JSON 列拼出来的检索用冗余
#:
#: **只在导出侧排除**，删除侧不受影响（删行不关心列）。
DERIVED_COLUMNS: tuple[str, ...] = (
    "text_search",
    "tags_text",
    "keywords_text",
    "authors_text",
)


def _selectable(table: Table):
    """导出用的列集合：去掉派生列。"""
    return [c for c in table.c if c.name not in DERIVED_COLUMNS]


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


def _jsonable(value: Any) -> Any:
    """把数据库取出的值转成可序列化的形式。

    SQLite 回来的 UUID 是 32 位 hex 字符串，datetime 是字符串；
    PostgreSQL 会是真正的 UUID 对象与 datetime。两边都要能落 JSON。
    """
    if isinstance(value, (uuid.UUID,)):
        return str(value)
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    # 兜底：list / dict 原样（JSONB 列），其余转字符串
    if isinstance(value, (list, dict)):
        return value
    return str(value)


def _dump(result) -> list[dict[str, Any]]:
    """把查询结果转成「每个值都可 JSON 序列化」的行列表。

    ## 为什么必须逐值过一遍

    SQLAlchemy 的 `Uuid` 列取出来是 `uuid.UUID` 对象（不是字符串），
    `json.dumps` 会直接抛 `TypeError: Object of type UUID is not JSON serializable`。

    2026-12-13 踩过：`_jsonable` 写了但只在个别地方用，purge 里
    `json.dumps(payload)` 落备份时炸掉 —— 而**导出接口当时是好用的**
    （FastAPI 的 JSONResponse 内部会转），所以单看接口测不出来。
    现在统一在取值处转换，导出与备份走同一条格式化路径。

    顺带把 `bytes` 解成字符串：SQLite 里 BLOB 列会回来 bytes，
    JSON 不认，而这类列（如 `text_search` 之外的二进制）在导出里极少，
    解不开就用 replace 兜住，不让一行坏数据拖垮整份备份。
    """
    return [{key: _jsonable(value) for key, value in row._mapping.items()} for row in result.all()]


def _org_user_ids(db: Session, org_id: uuid.UUID) -> list[uuid.UUID]:
    return list(db.scalars(select(User.id).where(User.org_id == org_id)).all())


def export_org(db: Session, org: Organization) -> dict[str, Any]:
    """把一个机构的全部业务数据导成 dict（不含二进制文件，只含文件键）。

    ## 为什么不打包成 zip 附 PDF

    导出要能「拿走并导入到别处」，而二进制文件（PDF / 图片）加起来可能是几百 MB。
    这里只给 `file_keys` 清单与元数据，需要原件时按 `GET /library/documents/{id}/file`
    逐个取（那个接口已有鉴权）。这样导出接口本身是纯 JSON，快且可 diff。

    ## 为什么用 `Base.metadata.sorted_tables` 遍历

    与删除同一条理由：**加新表不用改这个函数**。判据是「表里有 owner 列，
    且该列的值落在本机构的用户集合里」—— 不看表名，所以新表自动被覆盖。
    """
    user_ids = _org_user_ids(db, org.id)
    uid_set = set(user_ids)

    # 先取所有 id，后面按外键传递（避免每张表都写一遍关联条件）
    collected: dict[str, list[dict[str, Any]]] = {}
    seen_ids: dict[str, set[Any]] = {}

    for table in Base.metadata.sorted_tables:
        if table.name in ("organizations", "alembic_version"):
            continue
        ids: set[Any] = set()
        if table.name == "users":
            # `users` 的归属列是 `org_id`，不是 owner 列 —— 而它同时有 `mentor_id`，
            # 那个在 OWNER_COLUMNS 里（`mentor_feedback` 要用），于是通用分支
            # 会按「我是我的导师」去过滤，取出来是 0 行。
            # 2026-12-13 实测：导出里 users 为空，备份就没有账号信息。
            where = table.c.org_id == org.id
            rows = _dump(db.execute(select(*_selectable(table)).where(where)))
            if "id" in table.c:
                ids = {row[0] for row in db.execute(select(table.c.id).where(where)).all()}
        else:
            rows, ids = _rows_owned_by(db, table, uid_set)
        if not rows:
            continue
        collected[table.name] = rows
        seen_ids[table.name] = ids

    # 第二轮：按外键补齐「无 owner 列但有外键指向已收集行」的表
    # （search_hits / paper_sections / domain_extractions 这类）
    for _ in range(3):  # 固定 3 轮，够覆盖 3 层传递（run → hit → item）
        grew = False
        for table in Base.metadata.sorted_tables:
            if table.name in collected or table.name in ("organizations", "alembic_version"):
                continue
            rows, ids = _rows_linked_to(db, table, seen_ids)
            if rows:
                collected[table.name] = rows
                seen_ids[table.name] = ids
                grew = True
        if not grew:
            break

    # 文件键汇总（导出后要能取回原件）
    file_keys: list[dict[str, str]] = []
    for row in collected.get("documents", []):
        if row.get("file_key"):
            file_keys.append({"document_id": row["id"], "kind": "fulltext", "file_key": row["file_key"]})
    for row in collected.get("document_attachments", []):
        if row.get("file_key"):
            file_keys.append({"document_id": row.get("document_id"), "kind": "attachment", "file_key": row["file_key"]})
    for table_name in ("mentor_feedback_attachments", "experiment_attachments"):
        for row in collected.get(table_name, []):
            if row.get("file_key"):
                file_keys.append({"document_id": None, "kind": table_name, "file_key": row["file_key"]})

    return {
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "organization": {
            "id": str(org.id),
            "name": org.name,
            "slug": org.slug,
            "created_at": _jsonable(org.created_at),
        },
        "user_count": len(user_ids),
        "table_counts": {name: len(rows) for name, rows in sorted(collected.items())},
        "tables": collected,
        "file_keys": file_keys,
        "note": (
            "只含元数据与文件键，不含二进制文件本身。"
            "取原件：GET /api/v1/library/documents/{document_id}/file（需该机构账号的 token）。"
            "audit_logs 不在导出内 —— 它是系统审计记录，不属于机构业务数据。"
        ),
    }


def _rows_owned_by(
    db: Session, table: Table, uid_set: set[uuid.UUID]
) -> tuple[list[dict[str, Any]], set[Any]]:
    """取某表里「owner 列的值落在本机构用户集合内」的全部行。

    返回 `(可序列化的行, 原始 id 集合)`。

    ## 为什么要返回两样东西

    行要过 `_dump` 才能落 JSON，但那会把 `uuid.UUID` 变成字符串；
    而字符串再拿去 `.in_()` 拼 SQL 条件会炸
    （`'str' object has no attribute 'hex'` —— `Uuid` 列绑参时要 `.hex`）。
    2026-12-13 就是从这里爆的：`seen_ids` 取自 `_dump` 后的行，
    下一轮 `_rows_linked_to` 拿它们拼条件，全表都失败。

    所以内部传递一律用**原始类型**，只有最终返回给调用方才转字符串。
    代价是每张表多一次 `select id` —— 机构级操作是低频动作，值这个钱。
    """
    if not uid_set:
        return [], set()
    owner_col = next((table.c[name] for name in OWNER_COLUMNS if name in table.c), None)
    if owner_col is None:
        return [], set()
    where = owner_col.in_(list(uid_set))
    ids = (
        {row[0] for row in db.execute(select(table.c.id).where(where)).all()}
        if "id" in table.c
        else set()
    )
    return _dump(db.execute(select(*_selectable(table)).where(where))), ids


def _rows_linked_to(
    db: Session, table: Table, seen_ids: dict[str, set[Any]]
) -> tuple[list[dict[str, Any]], set[Any]]:
    """取某表里「外键指向已收集行」的全部行。返回 `(行, 原始 id 集合)`。"""
    from sqlalchemy import or_

    conditions = []
    for fk in table.foreign_keys:
        target = fk.column.table.name
        if target not in seen_ids or not seen_ids[target]:
            continue
        conditions.append(fk.parent.in_(list(seen_ids[target])))
    if not conditions:
        return [], set()
    where = or_(*conditions)
    ids = (
        {row[0] for row in db.execute(select(table.c.id).where(where)).all()}
        if "id" in table.c
        else set()
    )
    return _dump(db.execute(select(*_selectable(table)).where(where))), ids


# ---------------------------------------------------------------------------
# 删除
# ---------------------------------------------------------------------------


def _backup_path(org: Organization) -> Path:
    """备份文件路径：`{storage}/purge-backups/org-{slug}-{时间戳}.json`。

    机构名里的中文/空格不参与文件名 —— 只留 ASCII 字符，其余换成 `_`。
    理由：备份文件可能被拷到 Windows / Linux 之间，非 ASCII 文件名在
    两边的编码处理不一致（本项目已经踩过 `.bat` 的 OEM 代码页那一次）。
    """
    root = get_settings().storage_dir_path
    safe_slug = "".join(c if c.isalnum() and c.isascii() or c in "-_" else "_" for c in (org.slug or "org"))
    safe_slug = safe_slug.strip("_")[:40] or "org"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return root / BACKUP_SUBDIR / f"org-{safe_slug}-{stamp}.json"


def purge_org(db: Session, org: Organization) -> dict[str, Any]:
    """删除机构及其全部业务数据。**先备份，备份成功才删。**

    返回报告：每张表删了多少行、哪些表跳过及原因、备份文件路径、磁盘清理结果。

    抛 `ApiError` 的两种情况：
    - 备份写失败（`PURGE_BACKUP_FAILED`）—— 一行都没删
    - 孤儿复扫发现残留（`PURGE_INCOMPLETE`）—— 已在事务里回滚
    """
    user_ids = _org_user_ids(db, org.id)
    if not user_ids:
        # 空机构也允许删，但要走同一条路（备份 → 删 organizations），
        # 不能特判成「直接删一行」：那样两条路径会分叉，将来改一条忘另一条。
        pass

    uid_set = set(user_ids)

    # ---- 阶段 1：备份（失败即中止）
    payload = export_org(db, org)
    backup = _backup_path(org)
    try:
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        written = backup.stat().st_size
    except (OSError, TypeError, ValueError) as exc:
        raise ApiError(
            500,
            "PURGE_BACKUP_FAILED",
            f"备份文件写入失败，已中止删除（一行都没删）：{exc}",
        ) from exc
    if written < 200:
        # 空 JSON / 半个 JSON 也算失败：宁可删不掉，也不能在没有备份的情况下删
        raise ApiError(
            500,
            "PURGE_BACKUP_FAILED",
            f"备份文件只有 {written} 字节，内容不完整，已中止删除",
        )

    # ---- 阶段 2：删前先记一份「本来就有的孤儿」
    #
    # **只报新增的，不报历史遗留的。** 这是 2026-12-13 实测后改的：
    # 第一版是删完直接扫，结果在演示库上被 20 行**历史孤儿**挡住 ——
    # `experiment_records` / `paper_drafts` / `reviews` / `achievements` /
    # `submission_records` 的 `project_id` 指向 M1 换库时删掉的两个旧方向。
    # 那些孤儿与本次 purge 无关，但会让 purge 永远失败 ——
    # 而「一个只有清空全库才能用的功能」等于没有。
    #
    # 正确的问题是「我这次操作有没有搞坏什么」，所以比的是前后差集。
    orphans_before = set(find_orphans(db))

    # ---- 阶段 3：收集文件键（要在删行之前，删完就查不到了）
    file_keys = _collect_file_keys(db, uid_set, payload)

    # ---- 阶段 4：按拓扑倒序删
    report: dict[str, Any] = {
        "organization": {"id": str(org.id), "name": org.name},
        "backup_file": str(backup),
        "backup_bytes": written,
        "user_count": len(user_ids),
        "deleted": {},
        "skipped": {},
        # 删前就存在的孤儿（与本次无关，但要让人知道库里有历史问题）
        "orphans_preexisting": sorted(orphans_before),
    }
    deleted_ids: dict[str, set[Any]] = {}

    try:
        for table in reversed(Base.metadata.sorted_tables):
            if table.name in UNREACHABLE_TABLES or table.name in ("alembic_version",):
                continue
            if table.name in DEFERRED_TABLES:
                continue
            count = _delete_rows(db, table, uid_set, deleted_ids)
            if count:
                report["deleted"][table.name] = count

        # users：先把跨机构的 mentor 关系断开，再按 org 删
        # （自引用外键，同批删除时 SQLite 不校验，但 PostgreSQL 会）
        db.execute(
            update(User)
            .where(User.org_id == org.id)
            .values(mentor_id=None)
            .execution_options(synchronize_session=False)
        )
        db.execute(
            update(User)
            .where(User.mentor_id.in_(list(uid_set)))
            .values(mentor_id=None)
            .execution_options(synchronize_session=False)
        )
        n_users = db.execute(
            delete(User).where(User.org_id == org.id).execution_options(synchronize_session=False)
        ).rowcount
        if n_users:
            report["deleted"]["users"] = n_users

        # 最后删机构本身
        db.execute(delete(Organization).where(Organization.id == org.id))
        report["deleted"]["organizations"] = 1

        # ---- 阶段 5：孤儿复扫（事务内，只报本次新增的）
        orphans_after = set(find_orphans(db))
        introduced = sorted(orphans_after - orphans_before)
        if introduced:
            db.rollback()
            raise ApiError(
                500,
                "PURGE_INCOMPLETE",
                f"删除后新增 {len(introduced)} 处孤儿数据，已回滚：{introduced[:5]}",
            )
        db.commit()
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 - 任何异常都要回滚，不能半删
        db.rollback()
        raise ApiError(500, "PURGE_FAILED", f"删除失败，已回滚：{exc}") from exc

    # ---- 阶段 6：磁盘（提交之后再做，失败不影响数据一致性）
    report["files"] = _delete_files(file_keys)

    # ---- 阶段 7：跳过项与原因的原文
    report["skipped"] = {name: reason for name, reason in UNREACHABLE_TABLES.items()}
    return report


def _collect_file_keys(
    db: Session, uid_set: set[uuid.UUID], payload: dict[str, Any]
) -> list[dict[str, str]]:
    """收集要删的磁盘文件键 + 要清空的 pdf-images 目录前缀。"""
    keys: list[dict[str, str]] = list(payload.get("file_keys") or [])
    # 图表提取产物按 document_id 存目录，不随 file_key 走（与 delete_document 同一条理由）
    doc_ids = [row["id"] for row in payload.get("tables", {}).get("documents", [])]
    for doc_id in doc_ids:
        keys.append({"document_id": doc_id, "kind": "pdf_images", "file_key": f"pdf-images/{doc_id}"})
    return keys


def _delete_files(file_keys: Iterable[dict[str, str]]) -> dict[str, int]:
    """删磁盘产物。逐项兜异常 —— 数据已提交，文件删不掉不该报错给用户。"""
    from app.services import storage

    ok = failed = 0
    for item in file_keys:
        key = item.get("file_key")
        if not key:
            continue
        try:
            if item.get("kind") == "pdf_images":
                storage.delete_tree(key)
            else:
                storage.delete(key)
            ok += 1
        except (OSError, SystemExit):  # SystemExit：storage 层会接，双保险
            failed += 1
    return {"deleted": ok, "failed": failed}


def _delete_rows(
    db: Session,
    table: Table,
    uid_set: set[uuid.UUID],
    deleted_ids: dict[str, set[Any]],
) -> int:
    """删一张表里属于本机构的行，返回行数。

    判据两条，命中任一即删：
    1. 表有 owner 列，且值在本机构用户集合内
    2. 表的某个外键指向「本次已删过的行」

    第 2 条是给「无 owner 列但有外键」的表用的（search_hits / paper_sections /
    domain_extractions / paper_section_versions …）。它让新增这类表**不需要改本函数**。
    """
    from sqlalchemy import or_

    conditions = []
    owner_col = next((table.c[name] for name in OWNER_COLUMNS if name in table.c), None)
    if owner_col is not None and uid_set:
        conditions.append(owner_col.in_(list(uid_set)))

    for fk in table.foreign_keys:
        target = fk.column.table.name
        ids = deleted_ids.get(target)
        if ids:
            conditions.append(fk.parent.in_(list(ids)))

    if not conditions:
        return 0

    where = or_(*conditions)

    # 先记 id（下一层表要用），再删 —— 反过来就拿不到了
    ids = {row[0] for row in db.execute(select(table.c.id).where(where)).all()} if "id" in table.c else set()
    if ids:
        deleted_ids[table.name] = ids

    result = db.execute(delete(table).where(where).execution_options(synchronize_session=False))
    return int(result.rowcount or 0)


# ---------------------------------------------------------------------------
# 孤儿复扫（供 purge 与自检脚本共用）
# ---------------------------------------------------------------------------


def find_orphans(db: Session) -> list[str]:
    """扫描全库，返回「外键指向不存在的行」的清单。

    ## 为什么需要它

    删除顺序算错、或某张表既无 owner 列又无外键时，删完会留下孤儿。
    孤儿的特征很隐蔽：检索用 `INNER JOIN` 不会命中它们，所以**不报错、不可见**，
    只是表无限膨胀。`delete_document` 的 docstring 里记过一次。

    这里反过来用：删完立刻扫一遍，有残留就回滚。等于给删除逻辑配了一个
    「不看代码、只看结果」的验收器。

    ## 只查「非空外键」这一种孤儿

    `search_hits.document_id` 这类列允许为 NULL，且删文献时**刻意**置 NULL
    （检索历史要留着）。所以判据是 `外键列 IS NOT NULL AND 目标行不存在`。
    """
    problems: list[str] = []
    for table in Base.metadata.sorted_tables:
        for fk in table.foreign_keys:
            target = fk.column.table
            child_col = fk.parent
            parent_col = fk.column
            stmt = (
                select(func.count())
                .select_from(table)
                .where(
                    child_col.is_not(None),
                    ~select(parent_col).where(parent_col == child_col).exists(),
                )
            )
            try:
                n = db.execute(stmt).scalar_one()
            except Exception:  # noqa: BLE001 - 复杂外键（复合键）跳过，不阻断
                continue
            if n:
                problems.append(f"{table.name}.{child_col.name} → {target.name}: {n} 行")
    return problems


def assert_reachable_tables_registered() -> list[str]:
    """核对 `UNREACHABLE_TABLES` 是否覆盖了所有「既无 owner 列又无外键」的表。

    这是防「加了新表却忘了登记」的机械防线。返回值是未登记的表名（空表示合规）。
    由 `scripts/check_org_lifecycle.py` 与测试共同调用 —— 不加进 `create_app()`
    （那条教训见 `main.py` 的注释：每次建 app 都跑一遍会被放大 3134 倍）。
    """
    missing: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name in ("alembic_version",):
            continue
        if table.name in DEFERRED_TABLES:
            # users 由 `purge_org` 末尾按 org_id 单独删（要先断 mentor 自引用），
            # 不属于「无主表」—— 不跳过的话自检永远报它，久了就没人看这个报警了
            continue
        has_owner = any(name in table.c for name in OWNER_COLUMNS)
        if has_owner or table.foreign_keys:
            continue
        if table.name not in UNREACHABLE_TABLES:
            missing.append(table.name)
    return missing
