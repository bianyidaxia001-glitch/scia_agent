"""研究方向的请求 / 响应模型。"""

from __future__ import annotations

import uuid
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

#: 学科名（B9-12）。
#:
#: 改造前是 `Literal["material", "finance", "other"]` —— **写死三个值**，
#: 加一个学科就要改 schema、改前端下拉、再发一版。
#:
#: 现在是自由字符串：学科是**数据**，不是代码常量。允许的值由
#: `/domain/ontology` 的学科列表给（前端做下拉），后端只做长度与空白校验。
#:
#: 兼容：历史的 `material` / `finance` / `other` 仍然合法，老数据不用迁移。
#: 新值建议用中文学科名（`材料科学` / `金融经济` / `临床医学`），
#: 与 `documents.subject` 同一套词 —— 这样「按方向筛文献」才能对上。
SubjectName = str

#: 历史值的迁移建议（前端下拉可以把它们排在最后，标成「旧值」）
LEGACY_SUBJECTS: dict[str, str] = {
    "material": "材料科学",
    "finance": "金融经济",
    "other": "",
}


def _clean_subject(value: str | None) -> str | None:
    """规范化学科名：去首尾空白、限长。

    不校验「是否在已知学科里」—— 那会让「先在方向里写一个新学科、再入库文献」
    这种正常操作失败。学科合不合法由前端下拉约束，后端只挡脏数据。
    """
    if value is None:
        return None
    cleaned = value.strip()[:32]
    return cleaned or None


class ProjectCreate(BaseModel):
    """新建研究方向。"""

    name: str = Field(min_length=1, max_length=128, description="方向名，同一人下不可重名")
    subject: SubjectName = Field(default="", description="学科名（自由字符串，建议与 ontology 的学科词一致）")
    description: str | None = Field(default=None, max_length=500, description="一句话说明")
    color: str = Field(
        default="#2563eb", max_length=16, description="标识色，#rrggbb"
    )


class ProjectUpdate(BaseModel):
    """局部更新。全部可选，只传要改的字段。"""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    subject: SubjectName | None = Field(default=None, description="学科名")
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
