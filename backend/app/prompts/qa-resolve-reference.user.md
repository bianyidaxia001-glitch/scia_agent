---
task: qa-resolve-reference
role: user
version: qa-v3
---
最近对话（由旧到新）：
{history}

用户最新提问：{question}

请输出如下 JSON：
{{ "question": "改写后的自包含问题", "changed": true 或 false }}

要求：
- 中文提问就输出中文，不要翻译；
- 长度控制在 60 字以内；
- changed 表示是否真的做了改写（无指代时为 false）。
