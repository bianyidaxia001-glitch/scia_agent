---
task: review-section
role: user
version: review-section-v1
---
综述主题：{topic}

本节任务：**{heading}**
{intent}

本节可用的表格内容（序号 + 该篇在本节关心维度上的要点；没列出的维度表示原文未写）：
{excerpt}

本节可用的原文片段（编号即引用标记，只能引用下面出现过的编号）：
{chunks}

是否顺带产出 research_gaps：{wants_gaps}

请输出如下结构的 JSON：
{{
  "content": "本节正文，{max_chars} 字以内，含 [K1] 形式的引用标记",
  "used_rows": [1, 3],
  "research_gaps": ["研究空白（需要时给 3—5 条，否则给空数组）"]
}}

写作要求：
- `used_rows` 填**上面表格里用过的那几行的序号**，至少一个；它用来让读者回查依据；
- 段落内不要用 Markdown 标题、列表或加粗 —— 这是正文，标题由系统加；
- 若这一节所需的信息在片段里确实没有，正文写「资料不足，待补充」，`used_rows` 给空数组；
- 不要重复别的章节会说的事（例如本节不是「主要方法路线」，就不要逐一介绍方法）。
