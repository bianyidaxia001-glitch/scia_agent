"""结构化输出封装（菜单 #4 / #9 / #1 / #6 共用）。

## 为什么不直接让各页面调 `llm.chat_json`

直接调有三个问题：
1. **提示词各写一遍**：翻译、总结、关键词、论文生成、选题都要"给我 JSON"，重复劳动；
2. **schema 校验缺失**：模型偶尔漏字段或返回字符串而非数组，各调用点得自己防御，
   防御代码一不写就变成页面 500；
3. **失败文案不统一**：有的报 "internal error"，有的报中文，用户看到的信息质量参差。

本模块把这三件事收在一处：统一的提示词骨架 + JSON Schema 校验 + 中文可读错误。

## 绝对不要改 `llm.py`

`tests/test_qa.py` 用字符串路径 `app.services.llm.chat_json` 做 monkeypatch。
一旦改动 `llm.py` 里的导入方式或函数位置，1176 行测试会大面积变红，且短时间内查不出原因。
本模块只**调用** `llm.chat_json`，不修改它。若需要新的底层能力，在这里包装。

## 为什么要传 schema 而不只是"你返回 JSON"

"请返回 JSON" 这句话模型会遵守，但字段名、类型、嵌套结构全靠自由发挥。
传一份 `{"type": "object", "properties": {...}, "required": [...]}` 后：
- 提示词里能附带精确的字段说明，模型命中率明显提高；
- 返回后可以自动校验，缺字段直接抛出可读错误，而不是让前端 `undefined` 报错。
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from app.services.llm import LLMError, chat_json

logger = logging.getLogger(__name__)


class LLMJsonError(Exception):
    """结构化输出失败。`kind` 供上层决定 HTTP 状态码与提示文案。

    - `not_configured`：没配大模型 → 503，提示去 .env 配置
    - `invalid_response`：模型返回了但不是合格 JSON / 不符合 schema → 502，可重试
    - `network`：网络问题 → 504
    - `schema_mismatch`：JSON 合法但字段缺失或类型错 → 502，通常要调提示词
    """

    def __init__(self, message: str, *, kind: str = "invalid_response") -> None:
        super().__init__(message)
        self.kind = kind


# 系统提示词骨架：所有结构化调用共用，避免每个场景重复写「你是一个专业助手」这类空话
_SYSTEM_TEMPLATE = """你是一个严谨的科研辅助助手，服务于材料/物联网方向的科研人员。

输出要求（必须严格遵守）：
1. 只输出一个 JSON 对象，不要输出任何解释文字、不要用 Markdown 代码块包裹；
2. 严格按给定的 JSON Schema 输出字段名与类型，不要增删字段；
3. 无法确定的内容填空字符串或空数组，**不要编造**具体数字、文献标题、作者姓名；
4. 涉及推断而非文献原文的内容，在对应字段里明确写出这是推断。

当前任务的 JSON Schema：
{schema}
"""


def _schema_brief(schema: dict[str, Any]) -> str:
    """把 JSON Schema 压成给模型看的简短字段说明。

    不直接 dump 整个 schema：嵌套深、`additionalProperties` 这类元信息对模型没帮助，
    反而稀释了字段说明的注意力。
    """
    props = schema.get("properties", {})
    required = set(schema.get("required", []))
    lines: list[str] = []
    for name, spec in props.items():
        if not isinstance(spec, dict):
            continue
        type_name = spec.get("type", "any")
        desc = spec.get("description", "")
        mark = "（必填）" if name in required else "（可选）"
        lines.append(f"- {name}: {type_name}{mark} {desc}".rstrip())
    if not lines:
        return json.dumps(schema, ensure_ascii=False, indent=2)
    return "\n".join(lines)


def extract_structured(
    *,
    instruction: str,
    payload: str | dict[str, Any],
    schema: dict[str, Any],
    client: httpx.Client | None = None,
    temperature: float = 0.2,
    allow_repair: bool = True,
) -> tuple[dict[str, Any], str]:
    """调用大模型并返回符合 schema 的字典。

    Args:
        instruction: 这次要模型做什么（一句话，例：「把下面这段英文摘要翻译成中文」）
        payload: 待处理的材料。字符串直接当作正文；字典会被 JSON 序列化后作为上下文
        schema: 期望的输出结构，用来生成字段说明并做校验
        client: 可注入的 httpx 客户端，测试用 MockTransport
        temperature: 采样温度
        allow_repair: 校验失败时是否补一次「只补缺失字段」的重试

    Returns:
        (解析并校验后的 dict, 实际使用的模型名)

    Raises:
        LLMJsonError: 配置缺失 / 网络 / JSON 非法 / schema 不匹配
    """
    material = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    user_prompt = f"{instruction}\n\n材料：\n{material}"

    data, model = _call(
        schema=schema,
        user_prompt=user_prompt,
        client=client,
        temperature=temperature,
    )

    problems = validate_against_schema(data, schema)
    if not problems:
        return data, model

    if not allow_repair:
        raise LLMJsonError(
            "模型返回的结构不完整：" + "；".join(problems), kind="schema_mismatch"
        )

    # 补一次：把缺什么告诉模型，让它只补这些字段。
    # 不做无限重试 —— 模型要是理解不了 schema，重试十次也一样，反而让用户等更久。
    logger.info("结构化输出校验失败，尝试补全一次：%s", problems)
    repair_prompt = (
        f"{user_prompt}\n\n"
        f"你上一次的输出有以下问题：{'；'.join(problems)}。\n"
        "请重新输出完整 JSON，修正这些问题。仍然只输出 JSON 对象。"
    )
    data2, model2 = _call(
        schema=schema,
        user_prompt=repair_prompt,
        client=client,
        temperature=temperature,
    )
    problems2 = validate_against_schema(data2, schema)
    if problems2:
        raise LLMJsonError(
            "模型两次返回的结构都不完整：" + "；".join(problems2), kind="schema_mismatch"
        )
    return data2, model2


def _call(
    *,
    schema: dict[str, Any],
    user_prompt: str,
    client: httpx.Client | None,
    temperature: float,
) -> tuple[dict[str, Any], str]:
    """单次调用，把 LLMError 翻译成 LLMJsonError。"""
    system = _SYSTEM_TEMPLATE.format(schema=_schema_brief(schema))
    try:
        return chat_json(
            system=system,
            user=user_prompt,
            client=client,
            temperature=temperature,
        )
    except LLMError as exc:
        # 原样保留 kind，上层可以据此给不同的 HTTP 码
        raise LLMJsonError(str(exc), kind=getattr(exc, "kind", "invalid_response")) from exc


# ---------- schema 校验 ----------
# 只实现用得到的那几种约束。不引入 jsonschema 依赖：项目 requirements 里没有，
# 为一个 200 行的校验逻辑新增一个依赖不值得，而且自己写能给出中文错误文案。

_TYPE_MAP = {
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "array": list,
    "object": dict,
}


def validate_against_schema(
    data: Any, schema: dict[str, Any], *, path: str = ""
) -> list[str]:
    """按 schema 校验，返回问题描述列表（空列表 = 通过）。

    刻意只报「问题」不报异常：调用方要能一次拿到全部问题，而不是修一个抛一个。
    """
    problems: list[str] = []
    expected = schema.get("type")

    if expected == "object":
        if not isinstance(data, dict):
            return [f"{path or '根'} 应为对象，实际是 {type(data).__name__}"]
        props: dict[str, Any] = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in data:
                problems.append(f"缺少必填字段 {path + '.' if path else ''}{name}")
        for name, spec in props.items():
            if name in data and isinstance(spec, dict):
                problems.extend(
                    validate_against_schema(
                        data[name], spec, path=f"{path}.{name}" if path else name
                    )
                )
        return problems

    if expected == "array":
        if not isinstance(data, list):
            return [f"{path} 应为数组，实际是 {type(data).__name__}"]
        item_spec = schema.get("items")
        if isinstance(item_spec, dict):
            for idx, item in enumerate(data):
                problems.extend(
                    validate_against_schema(item, item_spec, path=f"{path}[{idx}]")
                )
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if isinstance(min_items, int) and len(data) < min_items:
            problems.append(f"{path} 至少要有 {min_items} 项，实际 {len(data)} 项")
        if isinstance(max_items, int) and len(data) > max_items:
            problems.append(f"{path} 最多 {max_items} 项，实际 {len(data)} 项")
        return problems

    if expected in _TYPE_MAP:
        # bool 是 int 的子类，用 integer 校验时会误放行 True/False，单独排除
        if expected == "integer" and isinstance(data, bool):
            return [f"{path} 应为整数，实际是布尔值"]
        if not isinstance(data, _TYPE_MAP[expected]):
            return [f"{path} 应为 {expected}，实际是 {type(data).__name__}"]

    enum_values = schema.get("enum")
    if isinstance(enum_values, list) and data not in enum_values:
        problems.append(f"{path} 的值 {data!r} 不在允许范围 {enum_values}")

    return problems
