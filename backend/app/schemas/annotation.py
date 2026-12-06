"""文献标注的请求 / 响应模型（B3-14）。"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.annotation import AnnotationColor, AnnotationKind  # noqa: F401  (枚举即白名单)
from app.schemas.note import NotePublic

#: 单条标注最多几个矩形。选中一整页文字可能拆出上百个行矩形，但那是「全选」，
#: 不是标注。30 个够覆盖「选中一段跨多行的文字」，再多就是误用。
MAX_RECTS = 30

#: 备注上限。够写两三段想法；超了说明该写成笔记而不是标注。
MAX_COMMENT = 4000

#: 选中原文上限。整页文字的字符数在 3000 上下，这里留一倍余量。
MAX_TEXT = 8000


class Rect(BaseModel):
    """一个归一化矩形。四个值都是 0~1 的小数（相对页面宽高）。

    ## 为什么允许 0 宽 / 0 高

    便签的锚点可以是一个「点」——前端用 `w=h=0.001` 表示，不禁止 0。
    但**必须挡掉负数与 >1**：负数会让矩形画到页外，>1 说明前端把像素传上来了，
    那正是这张表要防的事（存像素换屏就错位）。
    """

    model_config = ConfigDict(extra="forbid")

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(ge=0, le=1)
    h: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _fits_in_page(self) -> Rect:
        """右下角不得超出页面。超出说明前端算坐标时把页边距加进去了。"""
        if self.x + self.w > 1.0001 or self.y + self.h > 1.0001:
            raise ValueError("矩形超出页面范围（x+w 或 y+h > 1）")
        return self


class AnnotationCreate(BaseModel):
    """新建一条标注。"""

    model_config = ConfigDict(extra="forbid")

    page: int = Field(ge=1, le=10_000, description="页码，1 起")
    kind: AnnotationKind
    color: AnnotationColor = AnnotationColor.yellow
    rects: list[Rect] = Field(min_length=1, max_length=MAX_RECTS)
    text: str | None = Field(default=None, max_length=MAX_TEXT)
    comment: str | None = Field(default=None, max_length=MAX_COMMENT)

    @field_validator("text", "comment")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        """去首尾空白；空串归一成 None。

        空串与 None 在库里是两种值，而前端「没填」两种都可能传 ——
        归一成一种，后面判「便签有没有内容」才不会两边都写一遍。
        """
        if value is None:
            return None
        text = value.strip()
        return text or None

    @model_validator(mode="after")
    def _note_needs_comment(self) -> AnnotationCreate:
        """便签必须有内容。

        便签的可见形态就是「一个小图标 + 一段字」。没有字的便签在页面上是
        一个点不开、删不掉的灰块，用户会以为是渲染 bug。
        """
        if self.kind == AnnotationKind.note and self.comment is None:
            raise ValueError("便签必须填写备注内容")
        return self


class AnnotationUpdate(BaseModel):
    """修改标注。**只允许改颜色 / 备注 / 原文**。

    不允许改 `page` / `rects` / `kind`：改位置等于「在别处重新画一条」，
    让用户拖一下矩形就静默改掉锚点，之后侧栏里的「第 3 页」与图上位置对不上。
    要挪位置就删掉重画。
    """

    model_config = ConfigDict(extra="forbid")

    color: AnnotationColor | None = None
    comment: str | None = Field(default=None, max_length=MAX_COMMENT)


class AnnotationPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    page: int
    kind: str
    color: str
    rects: list[Rect]
    text: str | None = None
    comment: str | None = None
    created_at: datetime
    updated_at: datetime


class AnnotationList(BaseModel):
    items: list[AnnotationPublic]
    total: int


class AnnotationNoteResult(BaseModel):
    """「存为笔记」的结果（B3-16）。

    ## 为什么把收录条数回给前端

    笔记正文有 20000 字上限，标注多了会被截断。前端要能明确说出
    「已存为笔记，但只含前 12 条（共 20 条）」—— 只说「已保存」，
    用户会以为整份都进去了，回头对着笔记写论文时漏掉自己划过的重点。

    `included` 与 `truncated` 是冗余的（前者可由后者推），但前端要拿它显示数字：
    让它自己从 content 里数 `### ` 既脆弱又可能数错（正文里本来就可能出现 ###）。
    """

    note: NotePublic
    total: int
    included: int
    truncated: bool
