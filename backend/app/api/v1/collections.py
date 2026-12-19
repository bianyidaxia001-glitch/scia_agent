"""文献集合接口（M1-1，2026-12-19）。

前缀 `/library/collections`（Zotero 式集合树）。可见性：**仅本人**（个人组织习惯，同矩阵 / 答辩）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/library/collections` | 整棵树（嵌套 children，节点带 document_count）+ total |
| POST | `/library/collections` | 新建（`parent_id` 可空 = 根） |
| PATCH | `/library/collections/{id}` | 改名 / 移动（`parent_id: null` = 移到根） |
| DELETE | `/library/collections/{id}` | 删集合 + 子树 + 关联；**文献不删** |
| POST | `/library/collections/{id}/documents` | 加文献（幂等） |
| DELETE | `/library/collections/{id}/documents` | 移出文献（幂等） |

列表筛选：`GET /library/documents?collection_id=<uuid>`（写在 `library.py` 的 list_documents 里）。

⚠️ 路由前缀直接写 `/library/collections` —— 别用 `api/library.ts` 里那个 `BASE`
（那是 `/library/documents`，拼上去会撞 `/documents/{id}` 动态路由 → 422）。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.collection import (
    CollectionCreate,
    CollectionDocumentsRequest,
    CollectionList,
    CollectionMembershipResult,
    CollectionNode,
    CollectionUpdate,
)
from app.services import collection as collection_service

router = APIRouter(prefix="/library/collections", tags=["文献集合（M1）"])


@router.get("", response_model=CollectionList, summary="我的集合树（嵌套，带文献数）")
def list_collections(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CollectionList:
    roots, total = collection_service.list_tree(db, current_user)
    return CollectionList(
        items=[CollectionNode.model_validate(node) for node in roots], total=total
    )


@router.post(
    "",
    response_model=CollectionNode,
    status_code=status.HTTP_201_CREATED,
    summary="新建集合（parent_id 可空 = 根）",
)
def create_collection(
    payload: CollectionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CollectionNode:
    created = collection_service.create_collection(
        db, current_user, name=payload.name, parent_id=payload.parent_id
    )
    return CollectionNode.model_validate(
        {
            "id": created.id,
            "parent_id": created.parent_id,
            "name": created.name,
            "sort_order": created.sort_order,
            "document_count": 0,
            "created_at": created.created_at,
            "updated_at": created.updated_at,
            "children": [],
        }
    )


@router.patch("/{collection_id}", response_model=CollectionNode, summary="改名 / 移动集合")
def update_collection(
    collection_id: uuid.UUID,
    payload: CollectionUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CollectionNode:
    updated = collection_service.update_collection(db, current_user, collection_id, payload)
    return CollectionNode.model_validate(
        {
            "id": updated.id,
            "parent_id": updated.parent_id,
            "name": updated.name,
            "sort_order": updated.sort_order,
            "document_count": 0,
            "created_at": updated.created_at,
            "updated_at": updated.updated_at,
            "children": [],
        }
    )


@router.delete("/{collection_id}", summary="删除集合（含子集合；文献不删）")
def delete_collection(
    collection_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    return collection_service.delete_collection(db, current_user, collection_id)


@router.post(
    "/{collection_id}/documents",
    response_model=CollectionMembershipResult,
    summary="把文献加入集合（幂等）",
)
def add_collection_documents(
    collection_id: uuid.UUID,
    payload: CollectionDocumentsRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CollectionMembershipResult:
    changed, skipped = collection_service.add_documents(
        db, current_user, collection_id, payload.document_ids
    )
    return CollectionMembershipResult(changed=changed, skipped=skipped)


@router.delete(
    "/{collection_id}/documents",
    response_model=CollectionMembershipResult,
    summary="把文献移出集合（幂等）",
)
def remove_collection_documents(
    collection_id: uuid.UUID,
    payload: CollectionDocumentsRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CollectionMembershipResult:
    changed, skipped = collection_service.remove_documents(
        db, current_user, collection_id, payload.document_ids
    )
    return CollectionMembershipResult(changed=changed, skipped=skipped)
