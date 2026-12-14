"""逐段对照翻译的请求 / 响应模型。

对应需求方 11.13 点名的「小绿鲸式翻译呈现」：左原文、右译文，逐段对齐。
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, field_validator

from app.services.translate import (
    MAX_CHARS_PER_REQUEST,
    MAX_EXPORT_PAIRS,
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


class BilingualExportRequest(BaseModel):
    """导出双语对照 Word。

    段对由前端回传，因为译文在浏览器里（逐段翻的，可能只翻了其中几段）。
    不在这里重新调模型 —— 那会覆盖用户已看到的译文，也可能偷偷多烧一倍额度。
    """

    document_id: uuid.UUID
    pairs: list["BilingualPairItem"] = Field(
        min_length=1,
        max_length=MAX_EXPORT_PAIRS,
        description=f"单次最多 {MAX_EXPORT_PAIRS} 段（整篇长文超出时应分批导出）",
    )


class BilingualPairItem(BaseModel):
    """一段原文 + 其译文。译文为 null 表示这段没翻。"""

    index: int = Field(ge=0, description="段落序号，与 /segments 返回的一致")
    source: str = Field(max_length=8000)
    target: str | None = Field(default=None, max_length=8000)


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
    #: 检测出的原文语言：zh / en / unknown（文本太短判不出）。
    #: 前端据此选翻译方向 —— 中文文献再做 en2zh 就是「把中文复述一遍」，
    #: 演示时左右两栏看着一模一样，像功能坏了。
    detected_language: str = Field(
        default="unknown",
        description="原文语言检测结果：zh / en / unknown",
    )
    #: 建议的翻译方向。判不出时给 en2zh（库里多数是要读的外文文献）。
    suggested_direction: str = Field(
        default=DEFAULT_DIRECTION,
        description="建议翻译方向：en2zh / zh2en",
    )
    #: 汉字占比，0—1。给排查用：为什么方向是这个，看这个数字就明白。
    cjk_ratio: float = Field(default=0.0, description="汉字占有效字符的比例")
    items: list[DocumentSegment]
