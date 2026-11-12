from app.services.llm_json import extract_structured

def translate_text(text: str) -> dict:
    """逐段翻译"""
    instruction = "把下面这段英文文献内容逐段翻译成中文，保留段落结构。"
    schema = {
        "type": "object",
        "properties": {"translation": {"type": "string"}},
        "required": ["translation"],
    }
    result, _ = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result

def summarize_text(text: str) -> dict:
    """生成摘要"""
    instruction = "请将以下文献内容总结成一段中文摘要。"
    schema = {
        "type": "object",
        "properties": {"summary": {"type": "string"}},
        "required": ["summary"],
    }
    result, _ = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result

def extract_keywords(text: str) -> dict:
    """提取关键词"""
    instruction = "请提取输入文献的 3 到 8 个核心关键词。"
    schema = {
        "type": "object",
        "properties": {"keywords": {"type": "array", "items": {"type": "string"}}},
        "required": ["keywords"],
    }
    result, _ = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result