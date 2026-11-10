"""示例笔记的请求 / 响应模型（G08 样板页）。

## 为什么分成三个类，而不是一个

新手最容易写成「一个 Model 从头用到尾」。分开的理由：

- `DemoSampleCreateRequest`：**用户能填什么**。这里出现 `owner_id` 就是漏洞 —— 
  用户能指定这条数据属于谁，就能往别人账下塞数据。所以职责人只能来自登录态。
- `DemoSampleUpdateRequest`：**能改什么**。全部可选，因为 PATCH 语义是「只改传了的字段」；
  用 `None` 表示「没传」，service 里靠 `model_dump(exclude_unset=True)` 区分
  「传了 null」和「根本没传」。
- `DemoSamplePublic`：**能给用户看什么**。绝不直接 `return orm_object`，
  否则以后表里加了 `internal_note`、`deleted_at` 这类字段，会顺着响应体漏出去。

## 长度限制写在 schema 里，不写在页面上

`max_length` 写在 schema，后端就会真的拒绝超长输入。
只在 `el-input` 上加 `maxlength` 是**前端提示**，绕过前端直接调接口照样能塞进来。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class DemoSampleCreateRequest(BaseModel):
    """新建笔记。注意这里**没有** owner_id。"""

    title: str = Field(min_length=1, max_length=200, description="标题")
    content: str = Field(default="", max_length=20000, description="正文")


class DemoSampleUpdateRequest(BaseModel):
    """修改笔记。字段全可选，只更新显式传入的。"""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, max_length=20000)


class DemoSamplePublic(BaseModel):
    """对外返回的笔记。"""

    # from_attributes 让 service 能直接 DemoSamplePublic.model_validate(orm_obj)
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    content: str
    created_at: datetime
    updated_at: datetime
