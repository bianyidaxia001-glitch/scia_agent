"""P0 加固的用例：SSE 异常兜底（P0-1）与模型调用重试（P0-2）。

这两项的共同点是"只有出错时才走到"，正常路径的测试永远覆盖不到，
因此必须专门构造故障。
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.api.v1.qa import _sse
from app.services import llm


def _parse_sse(chunks: list[str]) -> list[dict]:
    events = []
    for chunk in chunks:
        for line in chunk.splitlines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
    return events


# ---------------- P0-1：SSE 兜底 ----------------


def test_sse_converts_exception_to_error_event():
    """事件流中途抛异常时，必须补一条 error 事件而不是直接断开。"""

    def events():
        yield {"type": "user", "message": "hi"}
        raise llm.LLMError("模型超时", kind="network")

    parsed = _parse_sse(list(_sse(events())))

    assert len(parsed) == 2
    assert parsed[0]["type"] == "user"
    assert parsed[1]["type"] == "error"
    assert "模型调用失败" in parsed[1]["message"]


def test_sse_converts_unexpected_exception():
    """非 LLMError 的意外异常同样要被兜住（不能只处理已知类型）。"""

    def events():
        yield {"type": "delta", "text": "半句"}
        raise RuntimeError("数据库连接断了")

    parsed = _parse_sse(list(_sse(events())))

    assert parsed[-1]["type"] == "error"
    assert "中断" in parsed[-1]["message"]
    # 不能把内部异常信息原文透给用户
    assert "数据库连接断了" not in parsed[-1]["message"]


def test_sse_normal_stream_has_no_error_event():
    def events():
        yield {"type": "user", "message": "hi"}
        yield {"type": "done", "message": "ok"}

    parsed = _parse_sse(list(_sse(events())))
    assert [item["type"] for item in parsed] == ["user", "done"]


# ---------------- P0-2：重试 ----------------


class _StubSettings:
    """测试用配置：只要 llm_configured 为真，chat_json 就会发起请求。"""

    LLM_BASE_URL = "http://llm.test.local"
    LLM_MODEL = "test-model"
    LLM_API_KEY = ""
    LLM_TIMEOUT_SECONDS = 5.0
    llm_configured = True


@pytest.fixture(autouse=True)
def _stub_llm_settings(monkeypatch):
    monkeypatch.setattr(llm, "get_settings", lambda: _StubSettings())
    monkeypatch.setattr(llm, "_BACKOFF_SECONDS", (0.0, 0.0))


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _json_body(content: str = '{"answer": "ok"}') -> dict:
    return {"model": "test-model", "choices": [{"message": {"content": content}}]}


def test_chat_json_retries_once_on_500(monkeypatch):
    """5xx 是服务端瞬时状态，应重试一次并成功。"""
    monkeypatch.setattr(llm, "_BACKOFF_SECONDS", (0.0, 0.0))
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json=_json_body())

    payload, model = llm.chat_json(
        system="s", user="u", client=_client(handler)
    )
    assert calls["n"] == 2
    assert payload == {"answer": "ok"}
    assert model == "test-model"


def test_chat_json_does_not_retry_on_400(monkeypatch):
    """4xx 是请求本身有问题，重试只会得到同样结果。"""
    monkeypatch.setattr(llm, "_BACKOFF_SECONDS", (0.0, 0.0))
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"error": "bad request"})

    with pytest.raises(llm.LLMError):
        llm.chat_json(system="s", user="u", client=_client(handler))
    assert calls["n"] == 1


def test_chat_json_retries_on_429(monkeypatch):
    """限流通常几秒后可用，值得重试。"""
    monkeypatch.setattr(llm, "_BACKOFF_SECONDS", (0.0, 0.0))
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": "rate limited"})
        return httpx.Response(200, json=_json_body())

    payload, _model = llm.chat_json(system="s", user="u", client=_client(handler))
    assert calls["n"] == 2
    assert payload == {"answer": "ok"}


def test_chat_json_gives_up_after_max_attempts(monkeypatch):
    """两次都失败要抛错，不能无限重试。"""
    monkeypatch.setattr(llm, "_BACKOFF_SECONDS", (0.0, 0.0))
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503, json={"error": "unavailable"})

    with pytest.raises(llm.LLMError):
        llm.chat_json(system="s", user="u", client=_client(handler))
    assert calls["n"] == llm._MAX_ATTEMPTS


def test_chat_json_retries_on_network_error(monkeypatch):
    """连接层异常（非 HTTP 状态）也要重试。"""
    monkeypatch.setattr(llm, "_BACKOFF_SECONDS", (0.0, 0.0))
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("connection refused")
        return httpx.Response(200, json=_json_body())

    payload, _model = llm.chat_json(system="s", user="u", client=_client(handler))
    assert calls["n"] == 2
    assert payload == {"answer": "ok"}
