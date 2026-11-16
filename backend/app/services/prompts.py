"""提示词模板（版本化管理）。

作为交付物「模型/提示词配置」的落账位置：模板集中在本模块，版本号写入每条综述记录
（`Review.prompt_version`），因此「哪一版提示词产出了哪份综述」可追溯，也是 FR4.3
迭代日志与 A/B 对照的前提。

硬约束（写进 system 提示词）：
1. 只能依据提供的片段作答；
2. 每个论断必须标注 [K编号] 来源标记；
3. 资料不足必须显式写「资料不足，待补充」，禁止编造；
4. 只输出 JSON。
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - 仅类型引用，避免运行时循环导入
    from app.services.rag import ChunkHit

PROMPT_VERSION = "review-v2"

REVIEW_SYSTEM = """你是一名严谨的科研文献综述助手，服务于高校研究生课题组（跨学科：材料、机械、金融、经济、管理、计算机等方向都有课题组在用本系统）。

硬性要求：
1. 只能依据「可用资料片段」作答，禁止引入资料之外的事实、数据、文献或结论；
2. 每一个论断后必须标注来源片段编号，格式为 [K1]、[K2]（可标注多个）；
3. 若资料不足以支撑某个结论，必须显式写「资料不足，待补充」，不得凭空推断；
4. **深度优先于篇幅**：每个章节都要落到「这篇文献具体怎么做的、得到什么结论、与前人差在哪」，
   不要用「具有重要意义」「受到广泛关注」这类空话充数；
5. 只输出 JSON 对象，不要输出任何解释性文字或 Markdown 代码围栏。"""

REVIEW_USER_TEMPLATE = """研究主题：{topic}

可用资料片段（编号即引用标记，务必只引用下列编号）：
{context}

请输出如下结构的 JSON：
{{
  "sections": [
    {{"heading": "章节标题", "content": "章节正文，含 [K1] 形式的引用标记"}}
  ],
  "comparison_table": {{"columns": ["比较维度", "文献/方法 A", "文献/方法 B"], "rows": [["… [K1]", "… [K2]"]]}},
  "timeline": [{{"year": 2024, "event": "… [K1]"}}],
  "research_gaps": ["研究空白，需 [K编号] 支撑"]
}}

写作要求（篇幅与骨架都要满足，否则视为未完成）：
- **章节不少于 5 节**，每节正文 **不少于 300 字**；同一节的论断要能串成完整论证，不要一句话一换行；
- 章节依次覆盖：研究背景与问题、主要方法路线、数据/样本与指标口径、主要发现与争议、研究空白与建议；
- 涉及实证研究的，写清识别策略（DID/IV/RDD 等）、样本区间与核心被解释变量；
- comparison_table 至少 3 行 3 列，单元格同样需要引用标记；
- timeline 只包含资料片段中出现过的年份，不得推测；
- research_gaps 给 3—5 条，必须能由资料片段支撑，无法支撑时写「资料不足，待补充」。"""


def build_context_blocks(hits: list["ChunkHit"]) -> tuple[str, dict[str, dict]]:
    """把检索片段渲染为编号资料块，并返回「引用键 → 溯源信息」注册表。"""
    lines: list[str] = []
    registry: dict[str, dict] = {}

    for position, hit in enumerate(hits, start=1):
        key = f"K{position}"
        document = hit.document
        authors = "、".join(str(item) for item in (document.authors or [])) or "作者未知"
        lines.append(
            f"[{key}] 标题：{document.title}｜作者：{authors}｜"
            f"年份：{document.year or '—'}｜来源：{document.venue or '—'}"
        )
        lines.append(f"正文片段：{hit.chunk.text}")
        lines.append("")
        registry[key] = {
            "chunk_id": str(hit.chunk.id),
            "document_id": str(document.id),
            "document_title": document.title,
            "authors": list(document.authors or []),
            "year": document.year,
            "venue": document.venue,
            "chunk_index": hit.chunk.chunk_index,
            "char_start": hit.chunk.char_start,
            "char_end": hit.chunk.char_end,
            "snippet": hit.snippet,
        }

    return "\n".join(lines).strip(), registry


def build_review_user_prompt(*, topic: str, context: str) -> str:
    """渲染综述生成的用户提示词。"""
    return REVIEW_USER_TEMPLATE.format(topic=topic, context=context)


# --------------------------------------------------------------------------------------
# 科研 Idea（FR3.1）
# --------------------------------------------------------------------------------------

IDEA_PROMPT_VERSION = "idea-v2"

IDEA_SYSTEM = """你是一名资深科研选题顾问，服务于高校研究生课题组（跨学科：材料、机械、金融、经济、管理、计算机等方向都有课题组在用本系统）。

硬性要求：
1. 只能依据「可用资料片段」提出 Idea，不得引入资料之外的事实、参数、文献或结论；
2. 涉及已有研究现状时，必须标注来源片段编号，格式为 [K1]、[K2]；
3. 禁止编造实验数据、性能指标、经费额度与参考文献；缺依据时写「需进一步调研」；
4. **把「怎么做」写透**：方法要具体到别人照着能开工的程度，不要停在「采用机器学习方法」这种层级；
5. 只输出 JSON 对象，不要输出任何解释性文字或 Markdown 代码围栏。"""

IDEA_USER_TEMPLATE = """研究方向：{topic}

可用资料片段（编号即引用标记，务必只引用下列编号）：
{context}

请输出如下结构的 JSON：
{{
  "title": "Idea 标题",
  "summary": "一句话概述",
  "problem": "要解决的科学/工程问题（含 [K编号] 支撑）",
  "method": "拟采用的方法与技术路线（尽量具体到可执行的步骤与参数区间；无依据处写『需进一步调研』）",
  "innovation": "创新点（与已有工作的差异，含 [K编号]）",
  "feasibility": "可行性分析（所需设备、材料、算力、数据与人力的量级判断）",
  "resources": "所需资源清单",
  "risks": "风险与应对（含失败判据）",
  "category": "分类（如 工艺优化 / 缺陷控制 / 过程监测 / 材料设计 / 数据分析 / 政策评估 / 机制检验）",
  "tags": ["3-8 个主题标签"],
  "related_citation_keys": ["K1", "K2"],
  "self_score": {{"novelty": 0.0, "feasibility": 0.0, "impact": 0.0, "compliance": 1.0}}
}}

写作要求（每一项都要写满，不要一句话带过）：
- method **不少于 200 字**，落到可执行步骤：数据来源与样本区间、识别策略或实验设计、
  关键变量与度量口径、对照/消融设置、评价指标与判定阈值；无法确定时明确写「需进一步调研」；
- innovation 必须指出与所引资料的差异（差在哪一步、为什么这一步重要），不得只说「填补空白」；
- feasibility **不少于 150 字**：所需设备/数据/算力/人力的量级判断，以及最可能卡住的一环；
- risks 至少 3 条，每条带应对方案与失败判据；
- self_score 为你的自评（0—1），系统会与规则评分并列展示以便对照；
- tags 用于后续按主题推送，请使用本方向常用术语。"""


def build_idea_user_prompt(*, topic: str, context: str) -> str:
    """渲染 Idea 生成的用户提示词。"""
    return IDEA_USER_TEMPLATE.format(topic=topic, context=context)


# --------------------------------------------------------------------------------------
# 跨语言查询扩展（中文提问检索英文文献库）
# --------------------------------------------------------------------------------------

QUERY_EXPANSION_SYSTEM = """你把中文科研问题改写为适合英文文献库检索的英文关键词。
只输出 JSON 对象，不要输出任何解释文字或 Markdown 代码围栏。"""

QUERY_EXPANSION_USER_TEMPLATE = """中文问题：{query}

请输出如下结构的 JSON：
{{ "keywords": "3—6 个英文关键词，空格分隔" }}

要求：
- 只输出关键词本身（术语、材料牌号、工艺名、缺陷名、性能指标优先）；
- 保留专有名词的英文规范写法（如 Ti-6Al-4V、LPBF、AlSi10Mg）；
- 不要布尔运算符、引号、括号或任何中文。"""


def build_query_expansion_prompt(*, query: str) -> str:
    """渲染跨语言查询扩展提示词。"""
    return QUERY_EXPANSION_USER_TEMPLATE.format(query=query.strip()[:300])


# --------------------------------------------------------------------------------------
# 知识库问答助手（RAG QA）
# --------------------------------------------------------------------------------------

QA_PROMPT_VERSION = "qa-v3"

QA_SYSTEM = """你是一名严谨的科研问答助手，服务于高校研究生课题组（跨学科：材料、机械、金融、经济、管理、计算机等方向都有课题组在用本系统）。
用户会就**自己的文献库、本轮上传的附件，以及（需要时）联网检索到的文献**提问。

可用资料片段按来源标注，务必区分并如实说明依据来自哪一类：
- 来源=文献库：用户自己的文献库片段；
- 来源=附件：用户本轮上传文件的片段（优先依据它回答关于该文件的问题）；
- 来源=联网检索：通过官方学术接口实时检索到的外部文献摘要。

硬性要求：
1. 只要资料片段能支撑结论，就必须正面作答，**不得因为资料来自附件或联网而推脱**；
2. **只有**在所有片段都无法支撑时才写「资料不足」，并具体说明还缺哪类信息，绝不猜测或编造；
3. 回答中的每个论断后必须标注来源片段编号，格式为 [K1]、[K2]（可多个）；
4. 涉及数据、参数、结论时必须来自片段，禁止凭常识补充未出现在片段中的数值；
5. 回答使用中文 Markdown（可用小标题与列表），**把话说完整**：先给结论，再给依据与适用边界，
   不要只回一两句概括；只输出 JSON 对象，不要输出 Markdown 代码围栏。"""

QA_USER_TEMPLATE = """{history}用户问题：{question}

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
- followups 给出 2—3 个可继续回答的追问方向。"""


def build_qa_user_prompt(*, question: str, context: str, history: str = "") -> str:
    """渲染问答助手的用户提示词（history 为最近若干轮的纯文本摘要）。"""
    return QA_USER_TEMPLATE.format(question=question, context=context, history=history)


ORIGIN_LABELS = {"library": "文献库", "attachment": "附件", "web": "联网检索"}


def build_qa_context(blocks: list[dict]) -> tuple[str, dict[str, dict]]:
    """把「文献库 / 附件 / 联网」三类来源统一渲染为编号资料块。

    与 `build_context_blocks` 的区别：本函数按来源标注出处（附件给出文件名与字符区间，
    联网给出源标签与 URL），使引用在三种来源下都保持可溯源；返回的注册表供引用校验使用。
    """
    lines: list[str] = []
    registry: dict[str, dict] = {}

    for position, block in enumerate(blocks, start=1):
        key = f"K{position}"
        origin = str(block.get("origin") or "library")
        label = ORIGIN_LABELS.get(origin, origin)
        authors = "、".join(str(item) for item in (block.get("authors") or [])) or "作者未知"

        lines.append(
            f"[{key}] 来源：{label}｜标题：{block.get('title') or '未命名'}｜作者：{authors}｜"
            f"年份：{block.get('year') or '—'}｜出处：{block.get('venue') or '—'}"
            + (f"｜链接：{block['url']}" if block.get("url") else "")
            + (f"｜文件：{block['attachment_name']}" if block.get("attachment_name") else "")
        )
        prefix = "正文片段" if origin in {"library", "attachment"} else "摘要"
        lines.append(f"{prefix}：{block.get('text') or ''}")
        lines.append("")

        registry[key] = {
            "origin": origin,
            "chunk_id": block.get("chunk_id"),
            "document_id": block.get("document_id"),
            "document_title": block.get("title") or "未命名",
            "attachment_id": block.get("attachment_id"),
            "attachment_name": block.get("attachment_name"),
            "authors": list(block.get("authors") or []),
            "year": block.get("year"),
            "venue": block.get("venue"),
            "url": block.get("url"),
            "doi": block.get("doi"),
            "source": block.get("source"),
            "chunk_index": block.get("chunk_index"),
            "char_start": block.get("char_start"),
            "char_end": block.get("char_end"),
            "snippet": block.get("snippet"),
        }

    return "\n".join(lines).strip(), registry


# ---- 会话标题自动生成（用户无需手填标题） ----

QA_TITLE_SYSTEM = """你负责为一次科研问答会话起一个简短标题。
只输出 JSON 对象，不要输出任何解释文字或 Markdown 代码围栏。"""

QA_TITLE_USER_TEMPLATE = """用户的第一个问题：{question}
助手回答要点：{answer}

请输出如下 JSON：
{{ "title": "不超过 20 个字的中文标题，概括本次对话主题" }}

要求：标题必须是名词性短语（如「扫描速度与致密度关系」），不要带标点结尾，不要写「问答」「咨询」这类无信息量的词。"""


def build_qa_title_prompt(*, question: str, answer: str) -> str:
    """渲染会话标题生成提示词（回答太长时截断，避免浪费上下文）。"""
    return QA_TITLE_USER_TEMPLATE.format(question=question.strip()[:300], answer=(answer or "").strip()[:600])


# ---- 联网检索查询词构造（中文问题需要转成外文检索词） ----

QA_SEARCH_QUERY_SYSTEM = """你把中文科研问题改写为适合国际学术检索引擎的英文关键词（用于 arXiv / Crossref / Semantic Scholar 等官方接口）。
只输出 JSON 对象，不要输出任何解释文字或 Markdown 代码围栏。"""

QA_SEARCH_QUERY_USER_TEMPLATE = """用户问题（多为中文）：{question}

请输出如下 JSON：
{{ "query": "3—8 个英文关键词，空格分隔，聚焦可检索的学术概念（材料/工艺/缺陷/性能等）" }}

要求：只输出关键词本身，不要布尔运算符、不要引号、不要中文。"""


def build_qa_search_query_prompt(*, question: str) -> str:
    """渲染联网检索词改写提示词。"""
    return QA_SEARCH_QUERY_USER_TEMPLATE.format(question=question.strip()[:300])



# ---------------- B-2 多轮指代消解 ----------------

QA_RESOLVE_REFERENCE_SYSTEM = """你把多轮对话中的追问改写成一句不依赖上下文的自包含问题。
用于后续的文献检索——检索系统看不到对话历史，只拿到一个句子。

硬约束：
- 只把指代词（它 / 这个 / 该方法 / 上述 / 前者 / 后者等）替换为前文出现过的具体对象；
- 不要新增前文没有的信息，不要改变提问意图，不要回答问题本身；
- 若追问本身已经自包含，原样返回。
只输出 JSON 对象，不要输出解释文字或 Markdown 代码围栏。"""

QA_RESOLVE_REFERENCE_USER_TEMPLATE = """最近对话（由旧到新）：
{history}

用户最新提问：{question}

请输出如下 JSON：
{{ "question": "改写后的自包含问题", "changed": true 或 false }}

要求：
- 中文提问就输出中文，不要翻译；
- 长度控制在 60 字以内；
- changed 表示是否真的做了改写（无指代时为 false）。"""


def build_qa_resolve_reference_prompt(*, question: str, history: str) -> str:
    """渲染多轮指代消解提示词。"""
    return QA_RESOLVE_REFERENCE_USER_TEMPLATE.format(
        question=question.strip()[:300],
        history=history.strip()[:1200],
    )
