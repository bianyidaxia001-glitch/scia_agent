---
task: qa
role: user
version: qa-v3
---
{history}用户问题：{question}

可用资料片段（编号即引用标记，务必只引用下列编号）：
{context}

请输出如下结构的 JSON：
{{
  "answer": "中文 Markdown 回答，含 [K1] 形式的引用标记",
  "citation_keys": ["K1", "K2"],
  "insufficient": false,
  "insufficient_reason": null,
  "supplements": ["基于资料给出的补充信息或使用建议（如局限、口径差异、需注意的边界）"],
  "followups": ["可继续追问的问题 1", "问题 2"]
}}

要求：
- citation_keys 只列出回答中**真正用到**的编号；
- 若片段确实无法支撑，把 insufficient 置为 true，在 insufficient_reason 中说明缺什么，
  同时 answer 中也要明确写出「资料不足」；
- supplements 用于给出基于资料的补充与建议（例如结论适用范围、与用户场景的差异、下一步验证建议），
  无内容时给空数组，不要编造；
- followups 给出 2—3 个可继续回答的追问方向。
