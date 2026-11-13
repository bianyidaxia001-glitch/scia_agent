"""文献翻译 / 总结 / 关键词（菜单 #4 的三个后端能力）。

翻译支持中英双向。方向用 `direction` 表达，取值只有两种：
- ``en2zh``：英译中（**默认**，与加入方向参数之前的行为一致，老调用不会坏）
- ``zh2en``：中译英

为什么方向做成参数而不是让模型自己判断：文献摘要里常混着中文标题和英文正文，
「自动识别语言」在混合文本上会猜错，而用户点「翻译成英文」时意图是明确的。
"""

from app.core.errors import ApiError
from app.services.llm_json import extract_structured

# 支持的方向 → 该方向的指令正文。
# 用 dict 而不是 if/else，是为了让「有哪些方向」在 import 时就能被枚举出来，
# 校验和提示都可以直接引用同一个来源。
_DIRECTION_INSTRUCTIONS: dict[str, str] = {
    "en2zh": "把下面这段英文文献内容翻译成中文，保留段落结构，不要总结，不要省略。",
    "zh2en": "Translate the following Chinese academic text into English. "
    "Keep the paragraph structure, do not summarise, do not omit anything.",
}

DEFAULT_DIRECTION = "en2zh"


def translate_text(text: str, direction: str = DEFAULT_DIRECTION) -> dict:
    """按指定方向翻译。

    非法方向抛 400 INVALID_DIRECTION：这是客户端参数错误，
    不能退化成默认方向——否则用户点「翻译成英文」却拿到中文，还以为模型坏了。
    """
    instruction = _DIRECTION_INSTRUCTIONS.get(direction)
    if instruction is None:
        raise ApiError(
            400,
            "INVALID_DIRECTION",
            f"不支持的翻译方向：{direction}；可选：{'、'.join(_DIRECTION_INSTRUCTIONS)}",
        )

    schema = {
        "type": "object",
        "properties": {"translation": {"type": "string"}},
        "required": ["translation"],
    }
    result, _ = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result


def translate_document(text: str) -> dict:
    instruction = "请将以下文献内容总结成一段中文摘要。"
    schema = {
        "type": "object",
        "properties": {"summary": {"type": "string"}},
        "required": ["summary"],
    }
    result, _ = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result


def extract_keywords(text: str) -> dict:
    instruction = "请提取输入文献的 3 到 8 个核心关键词。"
    schema = {
        "type": "object",
        "properties": {"keywords": {"type": "array", "items": {"type": "string"}}},
        "required": ["keywords"],
    }
    result, _ = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result
