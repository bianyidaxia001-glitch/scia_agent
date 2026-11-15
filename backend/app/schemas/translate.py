"""逐段对照翻译的请求 / 响应模型。

对应学长 11.13 点名的「小绿鲸式翻译呈现」：左原文、右译文，逐段对齐。
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, field_validator

from app.services.translate import (
    MAX_CHARS_PER_REQUEST,
    MAX_SEGMENTS_PER_REQUEST,
    SEGMENT_MAX_CHARS,
    DEFAULT_DIRECTION,
)


class SegmentItem(BaseModel):
    """一段原文。index 由调用方给，返回值按它归位。"""

    index: int = Field(ge=0, description="段落序号，调用方自定义，返回值原样带回")
    text: str = Field(min_length=1, max_length=SEGMENT_MAX_CHARS)

    @field_validator("text")
    @classmethod
    def _strip(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("段落内容不能为空")
        return text


class SegmentsTranslateRequest(BaseModel):
    """批量翻译若干段。"""

    document_id: uuid.UUID
    direction: str = Field(
        default=DEFAULT_DIRECTION,
        description="翻译方向：en2zh（英译中，默认）/ zh2en（中译英）",
    )
    segments: list[SegmentItem] = Field(
        min_length=1,
        max_length=MAX_SEGMENTS_PER_REQUEST,
        description=f"单次最多 {MAX_SEGMENTS_PER_REQUEST} 段",
    )

    @field_validator("segments")
    @classmethod
    def _check_total(cls, value: list[SegmentItem]) -> list[SegmentItem]:
        """总字数也设上限：段数达标但全是长段时，请求体仍可能过大。"""
        total = sum(len(item.text) for item in value)
        if total > MAX_CHARS_PER_REQUEST:
            raise ValueError(
                f"单次翻译总字数不能超过 {MAX_CHARS_PER_REQUEST}，当前 {total}"
            )
        return value


class TranslatedSegment(BaseModel):
    index: int
    text: str = Field(description="译文；模型漏掉这一段时为空字符串，前端据此显示「未翻译」")


class SegmentsTranslateResponse(BaseModel):
    translations: list[TranslatedSegment]


class DocumentSegment(BaseModel):
    """供对照阅读的一段原文。"""

    index: int
    text: str
    char_count: int


class DocumentSegmentsResponse(BaseModel):
    """某篇文献切好的段落列表。"""

    document_id: uuid.UUID
    document_title: str
    source: str = Field(description="pdf=有原文全文；metadata=只有题录与摘要")
    total_segments: int
    total_chars: int
    items: list[DocumentSegment]
