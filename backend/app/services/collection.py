"""文献集合（M1-1，2026-12-19）的业务逻辑：集合树 CRUD + 文献加入/移出。

## 权限口径（与矩阵 / 答辩一致：个人工作稿）

集合 **仅本人** 可见可改：别人的集合对你「不存在」→ 404 `COLLECTION_NOT_FOUND`。
管理员也不看别人的（不做「看别人的目录」）。

## 树的三条规则

1. **同父下不可重名**（`409 COLLECTION_NAME_TAKEN`）—— 在 service 层判，不靠 DB 索引
   （SQLite 唯一索引里 NULL 互不相等，根集合拦不住，见 `models/collection.py`）。
2. **不能把集合移进自己的子孙**（`422 COLLECTION_CYCLE`）—— 否则树成环、遍历死循环。
3. **删集合 = 删子树**（集合行 + 关联行）；**文献一行不动**。

## 计数只算当前用户可见的文献

`document_count` 与 `/library/documents` 的可见性口径一致（`library.visible_condition`）——
否则树上的数字会比点进去的列表多（同「研究方向」的教训，见 `services/project.py`）。
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.collection import Collection, CollectionDocument
from app.models.document import Document
from app.models.user import User
from app.schemas.collection import CollectionUpdate


def _get_owned(db: Session, user: User, collection_id: uuid.UUID) -> Collection:
    """取本人的集合；不存在 / 不是自己的 → 404（不泄露存在性）。"""
    collection = db.get(Collection, collection_id)
    if collection is None or collection.owner_id != user.id:
        raise ApiError(404, "COLLECTION_NOT_FOUND", "集合不存在或您无权访问")
    return collection


def _clean_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise ApiError(422, "COLLECTION_NAME_EMPTY", "集合名不能为空")
    return cleaned[:128]


def _name_taken(
    db: Session,
    *,
    owner_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    name: str,
    exclude_id: uuid.UUID | None = None,
) -> bool:
    """同级是否已有同名集合（`parent_id=None` 要在 Python 层用 is_(None) 查）。"""
    stmt = select(Collection.id).where(
        Collection.owner_id == owner_id,
        Collection.name == name,
    )
    stmt = stmt.where(
        Collection.parent_id.is_(None) if parent_id is None else Collection.parent_id == parent_id
    )
    if exclude_id is not None:
        stmt = stmt.where(Collection.id != exclude_id)
    return db.scalar(stmt.limit(1)) is not None


def _next_sort_order(db: Session, *, owner_id: uuid.UUID, parent_id: uuid.UUID | None) -> int:
    stmt = select(func.max(Collection.sort_order)).where(Collection.owner_id == owner_id)
    stmt = stmt.where(
        Collection.parent_id.is_(None) if parent_id is None else Collection.parent_id == parent_id
    )
    current = db.scalar(stmt)
    return int(current or 0) + 1


def _subtree_ids(db: Session, owner_id: uuid.UUID, root_id: uuid.UUID) -> list[uuid.UUID]:
    """从 root 往下收整棵子树的 id（含 root）。按层 BFS —— 集合量级小，循环安全。"""
    children: dict[uuid.UUID | None, list[uuid.UUID]] = {}
    rows = db.execute(
        select(Collection.id, Collection.parent_id).where(Collection.owner_id == owner_id)
    ).all()
    for cid, pid in rows:
        children.setdefault(pid, []).append(cid)
    out: list[uuid.UUID] = []
    queue: list[uuid.UUID] = [root_id]
    while queue:
        current = queue.pop(0)
        out.append(current)
        queue.extend(children.get(current, []))
    return out


def list_tree(db: Session, user: User) -> tuple[list[dict], int]:
    """整棵集合树（嵌套 `children`）+ 总数。计数只算当前用户可见的文献。"""
    from app.services.library import visible_condition  # noqa: PLC0415 - 避免循环导入

    rows = list(
        db.scalars(
            select(Collection)
            .where(Collection.owner_id == user.id)
            .order_by(Collection.sort_order, Collection.created_at)
        )
    )
    counts: dict[uuid.UUID, int] = {}
    if rows:
        count_rows = db.execute(
            select(CollectionDocument.collection_id, func.count())
            .join(Document, Document.id == CollectionDocument.document_id)
            .where(
                CollectionDocument.collection_id.in_([item.id for item in rows]),
                visible_condition(user),
            )
            .group_by(CollectionDocument.collection_id)
        ).all()
        counts = {cid: n for cid, n in count_rows}

    nodes: dict[uuid.UUID, dict] = {}
    for item in rows:
        nodes[item.id] = {
            "id": item.id,
            "parent_id": item.parent_id,
            "name": item.name,
            "sort_order": item.sort_order,
            "document_count": counts.get(item.id, 0),
            "created_at": item.created_at,
            "updated_at": item.updated_at,
            "children": [],
        }
    roots: list[dict] = []
    for item in rows:
        node = nodes[item.id]
        parent = nodes.get(item.parent_id) if item.parent_id is not None else None
        if parent is None:
            roots.append(node)
        else:
            parent["children"].append(node)
    return roots, len(rows)


def create_collection(
    db: Session, user: User, *, name: str, parent_id: uuid.UUID | None
) -> Collection:
    cleaned = _clean_name(name)
    if parent_id is not None:
        _get_owned(db, user, parent_id)  # 父集合不存在 / 不是自己的 → 404
    if _name_taken(db, owner_id=user.id, parent_id=parent_id, name=cleaned):
        raise ApiError(409, "COLLECTION_NAME_TAKEN", f"同级已存在同名集合：{cleaned}")
    collection = Collection(
        owner_id=user.id,
        parent_id=parent_id,
        name=cleaned,
        sort_order=_next_sort_order(db, owner_id=user.id, parent_id=parent_id),
    )
    db.add(collection)
    db.commit()
    db.refresh(collection)
    return collection


def update_collection(
    db: Session, user: User, collection_id: uuid.UUID, payload: CollectionUpdate
) -> Collection:
    collection = _get_owned(db, user, collection_id)
    fields = payload.model_fields_set

    new_name = collection.name
    if "name" in fields and payload.name is not None:
        new_name = _clean_name(payload.name)

    new_parent = collection.parent_id
    if "parent_id" in fields:
        new_parent = payload.parent_id
        if new_parent is not None:
            _get_owned(db, user, new_parent)  # 新父不存在 / 不是自己的 → 404
            # 成环检测：沿新父往上爬，爬到本集合 → 环
            cursor: uuid.UUID | None = new_parent
            while cursor is not None:
                if cursor == collection.id:
                    raise ApiError(
                        422, "COLLECTION_CYCLE", "不能把集合移动到它自己的子集合下面"
                    )
                parent_row = db.get(Collection, cursor)
                cursor = parent_row.parent_id if parent_row is not None else None

    if new_name != collection.name or new_parent != collection.parent_id:
        if _name_taken(
            db,
            owner_id=user.id,
            parent_id=new_parent,
            name=new_name,
            exclude_id=collection.id,
        ):
            raise ApiError(409, "COLLECTION_NAME_TAKEN", f"同级已存在同名集合：{new_name}")

    collection.name = new_name
    if new_parent != collection.parent_id:
        collection.parent_id = new_parent
        collection.sort_order = _next_sort_order(
            db, owner_id=user.id, parent_id=new_parent
        )
    db.commit()
    db.refresh(collection)
    return collection


def delete_collection(
    db: Session, user: User, collection_id: uuid.UUID
) -> dict[str, int]:
    """删集合及其整棵子树。**文献不删**，只删关联行。返回删除计数。"""
    collection = _get_owned(db, user, collection_id)
    ids = _subtree_ids(db, user.id, collection.id)
    links = db.execute(
        delete(CollectionDocument).where(CollectionDocument.collection_id.in_(ids))
    ).rowcount or 0
    db.execute(delete(Collection).where(Collection.id.in_(ids)))
    db.commit()
    return {"collections": len(ids), "links": int(links)}


def add_documents(
    db: Session, user: User, collection_id: uuid.UUID, document_ids: list[uuid.UUID]
) -> tuple[int, int]:
    """把文献加进集合（幂等）。不可见 / 不存在 / 已在集合里 → 计入 skipped。"""
    from app.services import library  # noqa: PLC0415 - 避免循环导入

    collection = _get_owned(db, user, collection_id)
    # 2026-12-21（全面检查 P3-8）：去重 + 一次 in_() 取回全部文献再做可见性判定。
    # 原来是逐 id `db.get(Document)` —— 批量加入 100 篇就是 100 条查询。
    unique_ids = list(dict.fromkeys(document_ids))
    docs_by_id: dict[uuid.UUID, Document] = {}
    if unique_ids:
        docs_by_id = {
            doc.id: doc
            for doc in db.scalars(
                select(Document).where(Document.id.in_(unique_ids))
            ).all()
        }
    wanted: list[uuid.UUID] = []
    for raw in unique_ids:
        document = docs_by_id.get(raw)
        if document is None or not library.is_visible(user, document):
            continue
        wanted.append(raw)

    existing: set[uuid.UUID] = set()
    if wanted:
        existing = set(
            db.scalars(
                select(CollectionDocument.document_id).where(
                    CollectionDocument.collection_id == collection.id,
                    CollectionDocument.document_id.in_(wanted),
                )
            )
        )
    to_add = [item for item in wanted if item not in existing]
    for doc_id in to_add:
        db.add(CollectionDocument(collection_id=collection.id, document_id=doc_id))
    db.commit()
    added = len(to_add)
    return added, max(0, len(document_ids) - added)


def remove_documents(
    db: Session, user: User, collection_id: uuid.UUID, document_ids: list[uuid.UUID]
) -> tuple[int, int]:
    """从集合里移出文献（幂等）。不在集合里的 → skipped。"""
    collection = _get_owned(db, user, collection_id)
    wanted = list(dict.fromkeys(document_ids))
    removed = db.execute(
        delete(CollectionDocument).where(
            CollectionDocument.collection_id == collection.id,
            CollectionDocument.document_id.in_(wanted),
        )
    ).rowcount or 0
    db.commit()
    return int(removed), max(0, len(document_ids) - int(removed))
