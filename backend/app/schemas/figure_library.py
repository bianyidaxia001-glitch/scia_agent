"""图库的数据形状（B5-30）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class FigureBrief(BaseModel):
    """列表里的一条。

    **不含图本身**：列表可能一次返回几十条，每条带 base64 会让响应到几 MB。
    取图走 `GET /figures/{id}/file`。
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    source: str
    chart_kind: str | None = None
    filename: str
    size: int | None = None
    width: int | None = None
    height: int | None = None
    dpi: int | None = None
    width_mm: int | None = None
    project_id: uuid.UUID | None = None
    note: str | None = None
    #: 来源实验记录 id（D1）。非 experiment 来源为 null
    source_id: uuid.UUID | None = None
    #: 出图参数与数据快照（D1）。非 experiment 来源为 null
    chart_spec: dict[str, Any] | None = None
    #: 数据是否已变（D1）。**只有列表/详情接口现算**，不落库 ——
    #: 存成列的话每次改实验都要回头刷一遍图库，那是必然漏刷的同步点。
    is_stale: bool = False
    created_at: datetime
    updated_at: datetime


class FigurePage(BaseModel):
    """分页结果。字段名与 `DocumentPage` / `PaperPage` 保持一致，前端好复用。"""

    items: list[FigureBrief]
    total: int
    page: int
    page_size: int


class FigureUpdateRequest(BaseModel):
    """改名 / 改备注 / 换课题。

    三项都可选（PATCH 语义）：只传要改的，其余不动。
    **不能改图本身** —— 换图是「再存一张」，不是「替换」：
    替换会让已经在用这张图的地方（PPT、成果页）悄悄变样。
    """

    title: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=500)
    project_id: uuid.UUID | None = None


class FigureCreateMeta(BaseModel):
    """上传时的元信息（表单字段，不是 JSON）。

    单独一个类而不是塞进接口签名：字段有 8 个，全写成 `Form(...)` 会让
    接口签名读不出重点。这里只做类型与默认值声明，校验在接口里做。
    """

    title: str = "未命名图"
    source: str = "upload"
    chart_kind: str | None = None
    width: int | None = None
    height: int | None = None
    dpi: int | None = None
    note: str | None = None
