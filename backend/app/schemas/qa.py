"""知识库问答助手的请求 / 响应模型（RAG QA）。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class QAScope(BaseModel):
    """会话知识范围（可选，默认覆盖整个可见文献库 + 本轮附件）。

    doc_ids 刻意用 str 而非 UUID：非法 id 由服务层统一校验并返回 400 INVALID_DOC_ID
    （与「文献不存在 / 不可见」的处理口径一致），而不是在请求校验阶段抛 422。
    """

    doc_ids: list[str] = Field(default_factory=list, max_length=100)
    tag: str | None = Field(default=None, max_length=64)
    year: int | None = Field(default=None, ge=1800, le=2100)
    #: 只看某个课题的文献（B4-23）。用 str 而非 UUID：与 `doc_ids` 同一口径 ——
    #: 非法值由服务层统一报 400 `INVALID_PROJECT_ID`，不在请求校验阶段抛 422。
    #:
    #: 与 `doc_ids` 是**交集**（AND），不是替换：用户可能想「在这个课题里挑这几篇」。
    #: 与 `tag` / `year` 同样 AND 叠加 —— 范围条件一律叠加，这是既有口径
    #: （见 `services/qa._scope_conditions`）。
    project_id: str | None = Field(default=None, max_length=64)


class QASessionCreate(BaseModel):
    """新建会话（标题与范围都可以不填：标题由 AI 依据对话主题自动生成）。"""

    title: str | None = Field(default=None, max_length=256)
    scope: QAScope = Field(default_factory=QAScope)


class QAAskRequest(BaseModel):
    """提问。"""

    question: str = Field(min_length=2, max_length=2000, description="自然语言问题")
    top_k: int | None = Field(default=None, ge=1, le=20, description="检索片段数，默认 8")
    scope: QAScope | None = Field(default=None, description="临时覆盖会话范围（一般留空）")
    web_search: bool = Field(
        default=True, description="库内与附件均无据时是否联网检索官方学术接口"
    )


class QACitation(BaseModel):
    """引用片段（可回溯到原文区间；区分文献库 / 附件 / 联网三种来源）。"""

    key: str
    origin: str = Field(default="library", description="library / attachment / web")
    chunk_id: str | None = None
    document_id: str | None = None
    document_title: str = "未命名"
    attachment_id: str | None = None
    attachment_name: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    url: str | None = None
    doi: str | None = None
    source: str | None = None
    chunk_index: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    snippet: str | None = None


class QAMessagePublic(BaseModel):
    """会话消息。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: str
    content: str
    citations: list[QACitation] = Field(default_factory=list)
    retrieval: dict[str, Any] = Field(default_factory=dict)
    model: str | None = None
    prompt_version: str | None = None
    latency_ms: int | None = None
    error: str | None = None
    created_at: datetime


class QASessionPublic(BaseModel):
    """会话摘要。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    title_source: str = "pending"
    scope: dict[str, Any] = Field(default_factory=dict)
    message_count: int
    created_at: datetime
    updated_at: datetime


class QAAttachmentPublic(BaseModel):
    """会话附件。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    file_name: str
    mime_type: str | None = None
    size_bytes: int
    text_source: str
    char_count: int
    chunk_count: int
    status: str
    error: str | None = None
    created_at: datetime


class QASessionDetail(QASessionPublic):
    """会话详情（含消息与附件）。"""

    messages: list[QAMessagePublic] = Field(default_factory=list)
    attachments: list[QAAttachmentPublic] = Field(default_factory=list)


class QAAskResponse(BaseModel):
    """一次提问的结果（含落库消息）。"""

    session: QASessionPublic
    user_message: QAMessagePublic
    assistant_message: QAMessagePublic


class QACapabilities(BaseModel):
    """问答能力自述。"""

    llm_configured: bool
    model: str | None
    prompt_version: str
    retrieval_backend: str
    visible_chunk_total: int
    default_top_k: int
    max_top_k: int
    auto_title: bool
    attachment_suffixes: list[str] = Field(default_factory=list)
    attachment_max_bytes: int
    web_search_sources: list[str] = Field(default_factory=list)
    web_search_enabled: bool
    note: str


class QADeleteResult(BaseModel):
    """删除结果。"""

    ok: bool = True
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)


class CitationHighlight(BaseModel):
    """片段内的命中区间（相对 text 的偏移，不是文档内偏移）。"""

    start: int
    end: int


class CitationContext(BaseModel):
    """引用片段的原文回溯结果（B-1）。"""

    origin: str = Field(description="library / attachment")
    title: str
    chunk_index: int
    text: str = Field(description="片段完整文本")
    char_start: int = Field(description="片段在文档/文件内的起始偏移")
    char_end: int = Field(description="片段在文档/文件内的结束偏移")
    char_count: int
    text_source: str = Field(description="pdf / metadata / attachment")
    highlight: CitationHighlight | None = Field(
        default=None, description="命中区间；无法精确定位时为 null"
    )
    context_before: str = ""
    context_after: str = ""
    note: str = Field(description="口径说明：片段来源与定位是否成功")
