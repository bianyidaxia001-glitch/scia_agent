"""文献集合（M1-1，2026-12-19）的请求 / 响应模型。"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class CollectionCreate(BaseModel):
    """新建集合。`parent_id=None` = 建在根上。"""

    name: str = Field(min_length=1, max_length=128, description="集合名（同级不可重名）")
    parent_id: uuid.UUID | None = Field(default=None, description="父集合；不传 = 根")


class CollectionUpdate(BaseModel):
    """改名 / 移动。两个字段都可选，只传要改的那个。

    **`parent_id` 传 `null` 是有效值**（移到根）—— 用 `model_fields_set` 区分
    「没传」与「传了 null」，`payload.model_fields_set` 里没有它 = 不动。
    """

    name: str | None = Field(default=None, min_length=1, max_length=128)
    parent_id: uuid.UUID | None = Field(default=None, description="新父集合；null = 移到根")


class CollectionNode(BaseModel):
    """集合树的一个节点（带子节点）。"""

    id: uuid.UUID
    parent_id: uuid.UUID | None = None
    name: str
    sort_order: int = 0
    document_count: int = Field(default=0, description="该集合内的文献数（只用当前用户可见的统计）")
    created_at: datetime
    updated_at: datetime
    children: list["CollectionNode"] = Field(default_factory=list)


class CollectionList(BaseModel):
    """整棵树 + 总数。"""

    items: list[CollectionNode]
    total: int = Field(default=0, description="集合总数（含子集合）")


class CollectionDocumentsRequest(BaseModel):
    """把一批文献加入 / 移出某个集合。"""

    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class CollectionMembershipResult(BaseModel):
    """加入 / 移出的结果。`skipped` = 已存在 / 不存在 / 不可见（没动到的都算）。"""

    changed: int = Field(default=0, description="这次真正新增（或移出）的条数")
    skipped: int = Field(default=0, description="没动到的条数（已存在 / 不可见 / 不在集合里）")
