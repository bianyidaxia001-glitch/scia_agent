"""`services/llm.py` 的纯函数用例（解析容错 + 重试判定 + 流式抽取）。

这三块是「模型输出不可控」的第一道闸：解析要能容忍围栏、废话、半截 JSON；
重试判定要分清「服务端瞬时故障」和「请求本身有问题」。它们不依赖网络，
所以用值测试而不是 mock —— 出错时能直接看到是哪个输入没处理好。

覆盖率背景（2026-11-22 实测）：`services/llm.py` 51.2%，104 行未覆盖，
主要就是这几个分支与 chat_json/chat_stream 的重试路径。
"""

from __future__ import annotations

import pytest

from app.services.llm import (
    LLMError,
    _should_retry_status,
    extract_partial_answer,
    parse_json_content,
)


# ---------------- parse_json_content ----------------


def test_parse_rejects_empty_content() -> None:
    """空内容要报 invalid_response，而不是抛 KeyError 或返回空 dict。"""
    with pytest.raises(LLMError) as exc:
        parse_json_content("")
    assert exc.value.kind == "invalid_response"


def test_parse_rejects_plain_text_without_json() -> None:
    """纯文本（模型没按格式输出）要明确报错，不能让调用方拿到半个结果。"""
    with pytest.raises(LLMError) as exc:
        parse_json_content("好的，我来分析一下这个问题。")
    assert exc.value.kind == "invalid_response"


def test_parse_strips_code_fence() -> None:
    """```json 围栏是模型最常见的多余包装，必须剥掉。"""
    content = '```json\n{"answer": "残余应力来自非均匀温度场"}\n```'
    assert parse_json_content(content) == {"answer": "残余应力来自非均匀温度场"}


def test_parse_extracts_json_between_prose() -> None:
    """模型常在 JSON 前后加解释文字：从第一个 { 到最后一个 } 截取。"""
    content = '以下是结果：{"score": 0.9, "tags": ["增材制造"]} 希望有用。'
    assert parse_json_content(content)["score"] == 0.9


def test_parse_rejects_non_object_json() -> None:
    """顶层是数组/数字时也算格式错 —— 调用方都按 dict 取键。"""
    with pytest.raises(LLMError) as exc:
        parse_json_content("[1, 2, 3]")
    assert "不是对象" in str(exc.value)


# ---------------- _should_retry_status ----------------


@pytest.mark.parametrize("status", [500, 502, 503, 504, 429])
def test_retryable_statuses(status: int) -> None:
    """5xx 与 429 是瞬时状态，值得重试。"""
    assert _should_retry_status(status) is True


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_non_retryable_statuses(status: int) -> None:
    """其余 4xx 重试只会得到同样结果，白白多等一轮。"""
    assert _should_retry_status(status) is False


# ---------------- extract_partial_answer ----------------


def test_extract_partial_stops_at_incomplete_escape() -> None:
    """流式场景：转义符只到一半时必须停下，返回已解析部分而不是抛异常。"""
    buffer = '{"answer": "第一行\\n第二行\\'
    assert extract_partial_answer(buffer) == "第一行\n第二行"


def test_extract_partial_returns_empty_without_answer_key() -> None:
    """还没吐到 answer 字段时返回空串，让前端保持「生成中」而不是闪一下空内容。"""
    assert extract_partial_answer('{"score": 0.5') == ""
