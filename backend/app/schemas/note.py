"""文献笔记的请求 / 响应模型（B-4）。

两种笔记共用一套模型：问答沉淀（`paragraph_index` 为空）与阅读摘录（有锚点）。
字段全为可选，让同一组接口能同时服务两种来源，不必调用方判断走哪条路。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class NoteCreate(BaseModel):
    content: str = Field(min_length=1, max_length=20000)
    title: str | None = Field(default=None, max_length=200)
    # 引用快照的条数上限。content 有 20000 字上限而 citations 原先没有，
    # 单条笔记可以写入任意体积的 JSON（实测 2000 条约 400KB 也能落库）。
    # 100 条足以覆盖一次问答的全部引用，同时把请求体规模拉回可控范围。
    citations: list[dict[str, Any]] = Field(default_factory=list, max_length=100)

    # ---- 阅读摘录的锚点（2026-12-02 / 2026-12-05）----
    # 段落序号。给了它就是一条「摘录」，不给就是「笔记」。
    # 上限 1e6：实测最长文献 892 段，留 3 个数量级余量够任何真实文档；
    # 卡上限是为了挡住误传 offset（前端把字符偏移当段落号传过一次）。
    paragraph_index: int | None = Field(default=None, ge=0, le=1_000_000)
    #: 页码（B3-18）。PDF 原文模式下摘录时用，**与段落号互斥**。
    page: int | None = Field(default=None, ge=1, le=100_000)
    # 前 / 后 16 字。64 字节够 16 个汉字（3 字节/字 = 48）+ 余量
    anchor_before: str | None = Field(default=None, max_length=64)
    anchor_after: str | None = Field(default=None, max_length=64)
    # 批注。允许空串（表示清空批注但保留摘录）
    comment: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _one_locator_only(self) -> "NoteCreate":
        """段落号与页码不能同时给。

        ## 为什么必须挡

        两套定位体系指向的不是同一个东西：段落号是「文本被切成第几段」，
        页码是「PDF 的第几页」。同时存下两个值，前端只能猜该用哪个 ——
        猜错的表现是「点摘录跳到一段毫不相干的正文」，而且**不报错**。

        挡在 schema 层而不是 service 层：这是请求本身的形状错了，
        422 比 400 更准确（与 `Rect` 越界同一口径）。
        """
        if self.paragraph_index is not None and self.page is not None:
            raise ValueError(
                "段落号与页码只能给一个：段落摘录用 paragraph_index，PDF 摘录用 page"
            )
        return self

    def is_excerpt(self) -> bool:
        """这条是不是阅读摘录（而不是问答沉淀）。

        判据是「有没有定位锚点」：段落号或页码任一即可。
        `content` 与 `comment` 都不参与判断 —— 只摘不评的摘录 comment 为空，
        但它仍是摘录。

        B3-18 之前只看 `paragraph_index`，于是 PDF 摘录会被当成问答沉淀：
        在「我的痕迹」里整条不显示（那里按这个判据过滤），而用户刚看到
        「已存为摘录」的成功提示 —— 一条存进去却看不见的摘录。
        """
        return self.paragraph_index is not None or self.page is not None


class NoteUpdate(BaseModel):
    """修改笔记。目前只开放批注与标题。

    **刻意不允许改 content / paragraph_index**：正文改了，锚点就对不上，
    这条摘录会安静地指向另一段。要改正文请删掉重摘。
    """

    comment: str | None = Field(default=None, max_length=4000)
    title: str | None = Field(default=None, max_length=200)


class NoteFromMessage(BaseModel):
    """把某条问答回答沉淀为笔记。"""

    message_id: uuid.UUID
    document_id: uuid.UUID
    title: str | None = Field(default=None, max_length=200)


class NotePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    title: str | None = None
    content: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    qa_session_id: uuid.UUID | None = None
    qa_message_id: uuid.UUID | None = None
    # 阅读摘录的锚点；段落号与页码最多一个、可以都为空（= 问答沉淀的笔记）
    paragraph_index: int | None = None
    #: 页码（B3-18）：PDF 原文模式下摘录才有
    page: int | None = None
    anchor_before: str | None = None
    anchor_after: str | None = None
    comment: str | None = None
    created_at: datetime
    updated_at: datetime


class NoteWithDoc(NotePublic):
    """全局笔记列表用：多带一个文献标题。

    ## 为什么单独一个 schema 而不是给 NotePublic 加字段

    `NotePublic` 是 `from_attributes` 直接从 ORM 转的，而 `DocumentNote`
    没有 `document_title` 列（标题在 `documents` 表上）。给它加一个必然为空的
    字段会让人以为「有时候能拿到」。分成两个：按文献查的不带标题（调用方
    本来就知道是哪篇），跨文献查的带标题（否则前端只能显示一串未知）。
    """

    document_title: str = ""
