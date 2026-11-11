from app.services.llm_json import extract_structured

def translate_document(text: str) -> dict:
    instruction = "你是一个专业的学术翻译助手。请将输入的英文文献内容翻译成中文，并生成一段中文摘要。"
    schema = {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "中文摘要内容"}
        },
        "required": ["summary"]
    }
    result_dict, model_name = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result_dict

def extract_keywords(text: str) -> dict:
    instruction = "你是一个专业的学术助手。请提取输入文献的 3 到 8 个核心关键词。"
    schema = {
        "type": "object",
        "properties": {
            "keywords": {"type": "array", "items": {"type": "string"}, "description": "提取的关键词列表，3-8个"}
        },
        "required": ["keywords"]
    }
    result_dict, model_name = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result_dict