---
task: qa-search-query
role: user
version: qa-v3
---
用户问题（多为中文）：{question}

请输出如下 JSON：
{{ "query": "3—8 个英文关键词，空格分隔，聚焦可检索的学术概念（材料/工艺/缺陷/性能等）" }}

要求：只输出关键词本身，不要布尔运算符、不要引号、不要中文。
