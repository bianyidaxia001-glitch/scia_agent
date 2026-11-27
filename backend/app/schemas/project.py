"""研究方向的请求 / 响应模型。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

#: 学科分流。与 Document 的学科标签同源，供前端按学科给方向分组或着色
SubjectKind = Literal["material", "finance", "other"]


class ProjectCreate(BaseModel):
    """新建研究方向。"""

    name: str = Field(min_length=1, max_length=128, description="方向名，同一人下不可重名")
    subject: SubjectKind = Field(default="other", description="学科分流")
    description: str | None = Field(default=None, max_length=500, description="一句话说明")
    color: str = Field(
        default="#2563eb", max_length=16, description="标识色，#rrggbb"
    )


class ProjectUpdate(BaseModel):
    """局部更新。全部可选，只传要改的字段。"""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    subject: SubjectKind | None = None
    description: str | None = Field(default=None, max_length=500)
    color: str | None = Field(default=None, max_length=16)
    is_archived: bool | None = Field(default=None, description="归档：不在切换条出现但数据保留")


class ProjectPublic(BaseModel):
    """列表项。`document_count` 由聚合查询填充，不是表字段。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    subject: str
    description: str | None
    color: str
    is_archived: bool
    created_at: datetime
    updated_at: datetime
    document_count: int = Field(default=0, description="该方向下的文献数（仅统计当前用户可见的）")
    #: 当前用户能否改名/删除/把文献归进来（本人或管理员）。
    #: 方向列表现在是全量返回的，前端要据此隐藏「编辑/删除」入口，
    #: 否则点下去会得到 404（写仍限本人），用户会以为功能坏了。
    can_edit: bool = Field(default=True, description="当前用户是否可修改该方向")


class ProjectList(BaseModel):
    """列表响应。附带「未分类」数量 —— 前端切换条要用，避免再发一次请求。"""

    items: list[ProjectPublic]
    uncategorized: int = Field(description="未归属任何方向的文献数")


class BatchProjectRequest(BaseModel):
    """批量改归属。`project_id=None` 表示移到未分类。"""

    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    project_id: uuid.UUID | None = None


class BatchProjectAssignment(BaseModel):
    """一条文献改之前的归属，供前端「撤销」还原（P3-⑱）。"""

    document_id: uuid.UUID
    project_id: uuid.UUID | None = Field(
        default=None, description="改之前所属方向；null 表示原来未分类"
    )


class BatchProjectResult(BaseModel):
    updated: int
    skipped: int = Field(description="不存在或无权修改的条数")
    previous: list[BatchProjectAssignment] = Field(
        default_factory=list,
        description=(
            "本次实际改动的那几条在**改之前**的归属。"
            "前端据此做撤销：把这些 id 按原值再批量提交一次即可。"
            "只有真正被改到的才在列表里 —— skipped 的不出现。"
        ),
    )
