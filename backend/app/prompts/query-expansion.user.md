---
task: query-expansion
role: user
version: query-expansion-v1
---
中文问题：{query}

请输出如下结构的 JSON：
{{ "keywords": "3—6 个英文关键词，空格分隔" }}

要求：
- 只输出关键词本身（术语、材料牌号、工艺名、缺陷名、性能指标优先）；
- 保留专有名词的英文规范写法（如 Ti-6Al-4V、LPBF、AlSi10Mg）；
- 不要布尔运算符、引号、括号或任何中文。
