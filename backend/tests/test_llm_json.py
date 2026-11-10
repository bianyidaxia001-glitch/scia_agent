"""结构化输出封装的验收用例（标定 `llm_json.py` 的失败语义）。

不触网：用 httpx.MockTransport 模拟 OpenAI 兼容端点，
同时通过 `llm_configured` 的真实判定路径，保证「没配模型」的分支也被覆盖。
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.services.llm_json import (
    LLMJsonError,
    extract_structured,
    validate_against_schema,
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary_zh": {"type": "string", "description": "中文摘要"},
        "keywords": {
            "type": "array",
            "description": "关键词",
            "items": {"type": "string"},
            "minItems": 3,
            "maxItems": 8,
        },
        "confidence": {"type": "number", "description": "把握程度 0-1"},
    },
    "required": ["summary_zh", "keywords"],
}


def _mock_client(content: str, *, status: int = 200) -> httpx.Client:
    """构造一个总是返回指定 content 的客户端。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status, text="upstream error")
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [{"message": {"content": content}}],
            },
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _configure_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    """让 llm_configured 判定为真，走真实请求分支（请求被 MockTransport 截获）。"""
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "LLM_BASE_URL", "http://mock.local/v1", raising=False)
    monkeypatch.setattr(settings, "LLM_MODEL", "test-model", raising=False)


class TestHappyPath:
    def test_returns_validated_dict_and_model_name(self) -> None:
        payload = {
            "summary_zh": "该文献研究了非晶合金的耐蚀性。",
            "keywords": ["非晶合金", "耐蚀性", "拉伸强度"],
            "confidence": 0.82,
        }
        client = _mock_client(json.dumps(payload, ensure_ascii=False))
        data, model = extract_structured(
            instruction="总结这篇文献",
            payload="原文……",
            schema=SCHEMA,
            client=client,
        )
        assert data["summary_zh"] == payload["summary_zh"]
        assert model == "test-model"

    def test_tolerates_code_fence(self) -> None:
        """模型常把 JSON 包在 ```json 里，底层 parse_json_content 应能剥掉。"""
        raw = '```json\n{"summary_zh": "摘要", "keywords": ["a", "b", "c"]}\n```'
        client = _mock_client(raw)
        data, _ = extract_structured(
            instruction="总结", payload="x", schema=SCHEMA, client=client
        )
        assert data["summary_zh"] == "摘要"


class TestSchemaValidation:
    def test_missing_required_field_triggers_repair(self) -> None:
        """首次缺字段 → 自动补一次 → 第二次合格就返回。"""
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                body = {"summary_zh": "只有摘要"}  # 缺 keywords
            else:
                body = {"summary_zh": "补齐了", "keywords": ["a", "b", "c"]}
            return httpx.Response(
                200,
                json={"model": "m", "choices": [{"message": {"content": json.dumps(body)}}]},
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        data, _ = extract_structured(
            instruction="总结", payload="x", schema=SCHEMA, client=client
        )
        assert data["summary_zh"] == "补齐了"
        assert calls["n"] == 2, "应恰好重试一次"

    def test_two_failures_raise_schema_mismatch(self) -> None:
        client = _mock_client(json.dumps({"summary_zh": "缺关键词"}))
        with pytest.raises(LLMJsonError) as excinfo:
            extract_structured(instruction="总结", payload="x", schema=SCHEMA, client=client)
        assert excinfo.value.kind == "schema_mismatch"
        assert "keywords" in str(excinfo.value)

    def test_repair_can_be_disabled(self) -> None:
        client = _mock_client(json.dumps({"summary_zh": "缺关键词"}))
        with pytest.raises(LLMJsonError) as excinfo:
            extract_structured(
                instruction="总结",
                payload="x",
                schema=SCHEMA,
                client=client,
                allow_repair=False,
            )
        assert excinfo.value.kind == "schema_mismatch"


class TestErrorMapping:
    def test_upstream_500_becomes_llm_json_error(self) -> None:
        client = _mock_client("", status=500)
        with pytest.raises(LLMJsonError) as excinfo:
            extract_structured(instruction="总结", payload="x", schema=SCHEMA, client=client)
        # 5xx 在 llm.py 里归为 network
        assert excinfo.value.kind in {"network", "invalid_response"}

    def test_non_json_content_raises_invalid_response(self) -> None:
        client = _mock_client("这不是 JSON，模型跑偏了")
        with pytest.raises(LLMJsonError) as excinfo:
            extract_structured(instruction="总结", payload="x", schema=SCHEMA, client=client)
        assert excinfo.value.kind == "invalid_response"

    def test_not_configured_propagates_kind(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.core.config import get_settings

        settings = get_settings()
        monkeypatch.setattr(settings, "LLM_BASE_URL", "", raising=False)
        monkeypatch.setattr(settings, "LLM_MODEL", "", raising=False)

        with pytest.raises(LLMJsonError) as excinfo:
            extract_structured(instruction="总结", payload="x", schema=SCHEMA)
        assert excinfo.value.kind == "not_configured"


class TestValidateAgainstSchema:
    def test_valid_payload_passes(self) -> None:
        assert validate_against_schema(
            {"summary_zh": "s", "keywords": ["a", "b", "c"]}, SCHEMA
        ) == []

    def test_wrong_type_reported_with_path(self) -> None:
        problems = validate_against_schema({"summary_zh": 123, "keywords": []}, SCHEMA)
        assert any("summary_zh" in p and "string" in p for p in problems)

    def test_array_min_items_enforced(self) -> None:
        problems = validate_against_schema({"summary_zh": "s", "keywords": ["a"]}, SCHEMA)
        assert any("至少要有 3 项" in p for p in problems)

    def test_array_max_items_enforced(self) -> None:
        problems = validate_against_schema(
            {"summary_zh": "s", "keywords": [str(i) for i in range(9)]}, SCHEMA
        )
        assert any("最多 8 项" in p for p in problems)

    def test_nested_array_item_type_checked(self) -> None:
        problems = validate_against_schema(
            {"summary_zh": "s", "keywords": ["a", "b", 3]}, SCHEMA
        )
        assert any("keywords[2]" in p for p in problems)

    def test_all_problems_returned_at_once(self) -> None:
        """一次返回全部问题，调用方不需要修一个跑一次。"""
        problems = validate_against_schema({}, SCHEMA)
        assert len(problems) == 2

    def test_boolean_rejected_for_integer(self) -> None:
        """bool 是 int 子类，不能混过 integer 校验。"""
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
        assert validate_against_schema({"n": True}, schema) != []
        assert validate_against_schema({"n": 1}, schema) == []

    def test_enum_enforced(self) -> None:
        schema = {
            "type": "object",
            "properties": {"level": {"type": "string", "enum": ["高", "中", "低"]}},
            "required": ["level"],
        }
        assert validate_against_schema({"level": "极高"}, schema) != []
        assert validate_against_schema({"level": "高"}, schema) == []


class TestPromptConstruction:
    def test_schema_fields_appear_in_prompt(self) -> None:
        """字段说明必须进提示词，否则模型不知道要输出什么。"""
        captured: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "model": "m",
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "summary_zh": "s",
                                        "keywords": ["a", "b", "c"],
                                    }
                                )
                            }
                        }
                    ],
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        extract_structured(
            instruction="总结这篇文献", payload="原文", schema=SCHEMA, client=client
        )

        system = captured["body"]["messages"][0]["content"]
        user = captured["body"]["messages"][1]["content"]
        assert "keywords" in system
        assert "summary_zh" in system
        assert "总结这篇文献" in user

    def test_payload_dict_is_serialised(self) -> None:
        captured: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "model": "m",
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {"summary_zh": "s", "keywords": ["a", "b", "c"]}
                                )
                            }
                        }
                    ],
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        extract_structured(
            instruction="总结",
            payload={"标题": "非晶合金"},
            schema=SCHEMA,
            client=client,
        )
        user = captured["body"]["messages"][1]["content"]
        assert "非晶合金" in user
