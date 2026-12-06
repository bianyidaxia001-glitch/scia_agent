"""分节撰写正文（B4-4）：「每节读相关几行表格」。

## 为什么不再一次写完

原来的实现用一次模型调用产出全部章节。它有两个改不掉的问题：

1. **上下文被稀释**。10 篇文献、12 个片段塞进一个提示词，模型只能平均用力，
   「方法路线」那一节里会混进只有结论的文献；
2. **无法回答「这段文字依据哪几行」**。一次调用拿到的是整块上下文，
   说不清某一节用了哪几篇 —— 而抽取表已经把「哪篇有什么」摆得很清楚了，
   不用它反而是浪费。

分节之后：某一节只看到**与它相关的那几行**，以及这些文献的片段；
模型还要回报用了哪几行（`used_rows`），系统再按实际引用**校验一遍**。

## 行的选取：按维度匹配，不是按关键词检索

每节声明它最需要哪几列（`dimensions`），然后在表里数「这一行在这些列上有几格
有内容」。选有内容最多的前 N 行。

不用关键词检索：表格只有 5–10 行，检索的召回噪音比收益大；
而且「方法路线」这一节要看的就是「方法」这一列，不需要猜。

## 追溯的两条来源，取并集

- **声明**：模型回 `used_rows`（本节摘录里的序号）→ 验范围、映射回文献 id；
- **实际引用**：正文里出现的 `[K3]` → 按 registry 反查是哪篇的片段。

只信声明，模型可能漏报；只信引用，模型可能写了没标注的句子（那正是
`claim_audit` 要抓的）。两者取并集，前端显示「依据」，用户点过去能核对。

## 越界引用要记下来

每节只被给了它那几篇的 `[K#]`。若正文里出现别的编号，说明模型在编 ——
`out_of_scope_keys` 记下它们，前端标出来。这比在服务端删掉句子更诚实：
删了用户看不到问题，留着标记才有人去核。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from app.services import prompt_store
from app.services.llm import chat_json

logger = logging.getLogger(__name__)

#: 引用标记。与 `review.CITATION_RE` 同口径（`[K12]`）；不共用只为避免循环导入。
KEY_RE = re.compile(r"\[(K\d+)\]")

#: 每节最多给几行表格。8 行足够覆盖「方法有 8 种不同做法」这种规模，
#: 再多提示词会变长而信息密度下降（同一批结论重复出现）。
MAX_ROWS_PER_SECTION = 8

#: 一节正文的长度上限（写进提示词）。500 字 × 5 节 ≈ 2500 字，
#: 与原来一次生成 5 节 × 300 字的下限同量级。
MAX_SECTION_CHARS = 1200


@dataclass(frozen=True, slots=True)
class SectionSpec:
    """一节的定义：写什么、看哪几列。"""

    key: str
    heading: str
    #: 这一节要写的内容（进提示词，不是给用户看的）
    intent: str
    #: 最需要的表格列。按词根匹配实际维度名（用户可能把「方法」改成「技术路线」）
    dimensions: tuple[str, ...]
    #: 是否要顺带产出 research_gaps（只有最后一节要）
    wants_gaps: bool = False


#: 固定的五节。**章节顺序本身就是论证顺序**：问题 → 怎么做 → 数据 → 发现 → 空白。
#: 顺序不交给模型决定：一次生成时它会给 5 个「重要」的标题，但顺序常常是乱的。
SECTION_PLAN: tuple[SectionSpec, ...] = (
    SectionSpec(
        key="background",
        heading="研究背景与问题",
        intent=(
            "说明这批文献共同面对的问题是什么、为什么值得研究。"
            "只写资料里有的：哪类材料/场景、什么指标不达标或有争议。"
        ),
        dimensions=("结论", "局限", "样本"),
    ),
    SectionSpec(
        key="methods",
        heading="主要方法路线",
        intent=(
            "按方法路线归类（不要一篇一段地罗列）。写清每条路线的具体做法、"
            "关键参数或识别策略，以及不同路线之间的差别。"
        ),
        dimensions=("方法",),
    ),
    SectionSpec(
        key="data",
        heading="数据、样本与指标口径",
        intent=(
            "写清各篇用的数据来源、样本规模与区间、指标如何定义。"
            "口径不一致的地方要点出来 —— 那是结论不可比的原因。"
        ),
        dimensions=("样本", "数据", "指标"),
    ),
    SectionSpec(
        key="findings",
        heading="主要发现与争议",
        intent=(
            "写清各篇的主要结论，尤其是相互冲突或方向相反的结论。"
            "对每个结论说明它是在什么条件下得到的。"
        ),
        dimensions=("结论", "发现", "结果"),
    ),
    SectionSpec(
        key="gaps",
        heading="研究空白与建议",
        intent=(
            "基于上面各篇的局限与未覆盖的情形，列出 3—5 条值得做的后续工作。"
            "每条都要能指回具体某篇的局限或未讨论之处。"
        ),
        dimensions=("局限", "不足", "展望", "结论"),
        wants_gaps=True,
    ),
)


@dataclass(slots=True)
class SelectedRow:
    """被选中进某一节的那一行。"""

    #: 摘录里的序号（1 起，**本地编号**，只在这一节内有效）
    number: int
    #: 表格里的全局序号（1 起），用于回查
    global_number: int
    document_id: str
    title: str
    year: int | None
    #: 只保留本节关心的列，且只保留有内容的（`not_reported` 的不进提示词）
    cells: dict[str, str] = field(default_factory=dict)


def _matches(dimension: str, preferred: tuple[str, ...]) -> bool:
    """维度名与偏好词是否算同一类（双向包含）。

    `「研究方法」` 与偏好 `「方法」` 算匹配；`「技术路线」` 与 `「方法」` 不算 ——
    后者要靠用户在配置里把这个维度叫得能认出来，而不是靠同义词表硬猜。
    """
    name = dimension.strip().lower()
    for word in preferred:
        target = word.strip().lower()
        if name == target or target in name or name in target:
            return True
    return False


def match_dimensions(dimensions: list[str], spec: SectionSpec) -> list[str]:
    """挑出这一节要看的列。**一个都没匹配上时返回全部列**。

    返回全部而不是空：用户可能把四个维度全改成了「识别策略 / 样本区间 / 主要结论 /
    局限」，此时「背景」那节按词根只能匹配到「主要结论」。宁可多看两列，
    也不要让某一节拿到空表格 —— 那会直接产出「资料不足」。
    """
    hit = [dim for dim in dimensions if _matches(dim, spec.dimensions)]
    return hit or list(dimensions)


def _usable_text(cell: object) -> str:
    """取单元格里能被写作用到的文字（含人工填写的）。"""
    if not isinstance(cell, dict):
        return ""
    if str(cell.get("status") or "") == "cleared":
        return ""
    return str(cell.get("text") or "").strip()


def select_rows(
    table: dict, spec: SectionSpec, *, limit: int = MAX_ROWS_PER_SECTION
) -> tuple[list[SelectedRow], list[str]]:
    """挑出这一节要用的行，返回 `(行, 用到的列名)`。

    排序键：本节关心列上有内容的格数（降序），再按原文顺序（稳定）。
    一格有内容的都没有的行**不进提示词** —— 它在表里是「原文未写」，
    塞进去只会让模型拿一句「资料不足」凑字。
    """
    dimensions = [str(item) for item in (table.get("dimensions") or [])]
    dims = match_dimensions(dimensions, spec)
    rows = table.get("rows") or []

    scored: list[tuple[int, int, dict, dict[str, str]]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        cells = row.get("cells") if isinstance(row.get("cells"), dict) else {}
        usable: dict[str, str] = {}
        for dim in dims:
            text = _usable_text(cells.get(dim))
            if text:
                usable[dim] = text
        if usable:
            scored.append((len(usable), index, row, usable))

    scored.sort(key=lambda item: (-item[0], item[1]))
    selected: list[SelectedRow] = []
    for number, (_count, index, row, usable) in enumerate(scored[:limit], start=1):
        selected.append(
            SelectedRow(
                number=number,
                global_number=index + 1,
                document_id=str(row.get("document_id") or ""),
                title=str(row.get("document_title") or "未命名文献"),
                year=row.get("year") if isinstance(row.get("year"), int) else None,
                cells=usable,
            )
        )
    return selected, dims


def build_excerpt(rows: list[SelectedRow]) -> str:
    """把选中的行渲染成提示词里的小表。

    ## 为什么带序号

    模型要回 `used_rows: [1,3]`，序号是它与系统之间唯一的坐标。
    不带序号就只能回标题 —— 而标题常常 80 字、还容易被改写。
    """
    if not rows:
        return "（本次没有可用的表格内容）"
    lines: list[str] = []
    for row in rows:
        meta = " · ".join(str(item) for item in (row.year,) if item is not None)
        head = f"{row.number}. {row.title}"
        if meta:
            head += f"（{meta}）"
        lines.append(head)
        for dim, text in row.cells.items():
            lines.append(f"   - {dim}：{text}")
        lines.append("")
    return "\n".join(lines).strip()


def allowed_keys(rows: list[SelectedRow], registry: dict[str, dict]) -> dict[str, list[str]]:
    """本节可用的 `[K#]`：只属于选中这几篇的编号。"""
    wanted = {row.document_id for row in rows if row.document_id}
    result: dict[str, list[str]] = {}
    for key, meta in registry.items():
        document_id = str(meta.get("document_id") or "")
        if document_id in wanted:
            result.setdefault(document_id, []).append(key)
    for keys in result.values():
        keys.sort(key=lambda item: int(item[1:]))
    return result


def build_chunks_block(rows: list[SelectedRow], registry: dict[str, dict]) -> tuple[str, set[str]]:
    """渲染本节可用的片段块，返回 `(文本, 可用编号集合)`。

    只给 `snippet`（检索时截好的那一段），不是整块正文 —— 一节写 300–500 字，
    给整块会诱导它把整段抄进来。
    """
    by_doc = allowed_keys(rows, registry)
    lines: list[str] = []
    usable: set[str] = set()
    for row in rows:
        keys = by_doc.get(row.document_id, [])
        if not keys:
            continue
        lines.append(f"【{row.title}】")
        for key in keys:
            meta = registry.get(key) or {}
            lines.append(f"[{key}] {str(meta.get('snippet') or '').strip()}")
            usable.add(key)
        lines.append("")
    if not lines:
        return "（本节没有可引用的原文片段）", usable
    return "\n".join(lines).strip(), usable


def parse_section_payload(payload: dict, rows: list[SelectedRow]) -> tuple[str, list[int], list[str]]:
    """解析模型返回：`(正文, 声明的行号, 研究空白)`。

    ## 容错三条

    1. `content` 缺失但给了 `sections[0].content`：旧提示词/模型惯性，取第一条；
    2. `used_rows` 里的非法项（越界、非数字、标题字符串）**逐个丢弃**，
       不因为一个坏值把整节丢进「解析失败」；
    3. `research_gaps` 只收字符串，最多 8 条。
    """
    content = payload.get("content")
    if not isinstance(content, str) or content.strip() == "":
        sections = payload.get("sections")
        if isinstance(sections, list) and sections and isinstance(sections[0], dict):
            content = str(sections[0].get("content") or "")
    text = str(content or "").strip()

    declared: list[int] = []
    raw_rows = payload.get("used_rows")
    if isinstance(raw_rows, list):
        by_title = {row.title: row.number for row in rows}
        for item in raw_rows:
            number: int | None = None
            if isinstance(item, bool):
                continue
            if isinstance(item, int):
                number = item
            elif isinstance(item, str):
                stripped = item.strip()
                if stripped.isdigit():
                    number = int(stripped)
                elif stripped in by_title:
                    number = by_title[stripped]
            if number is not None and 1 <= number <= len(rows) and number not in declared:
                declared.append(number)

    gaps: list[str] = []
    raw_gaps = payload.get("research_gaps")
    if isinstance(raw_gaps, list):
        for item in raw_gaps:
            text_item = str(item).strip()
            if text_item and text_item not in gaps:
                gaps.append(text_item)
            if len(gaps) >= 8:
                break

    return text, declared, gaps


def used_documents(
    *, content: str, declared: list[int], rows: list[SelectedRow], registry: dict[str, dict]
) -> list[dict]:
    """这一节实际用了哪几行 = 模型声明 ∪ 正文引用到的编号所属文献。

    ## 为什么取并集

    - 只信声明：模型经常漏报（尤其写到第三、四节时忘了 `used_rows`）；
    - 只信引用：正文里可以有没标注的句子（`claim_audit` 会抓，但那是另一层）。

    两边都不完整，并集才接近真实。
    """
    used: dict[str, dict] = {}

    for number in declared:
        row = rows[number - 1]
        used.setdefault(
            row.document_id,
            {
                "document_id": row.document_id,
                "title": row.title,
                "row_number": row.global_number,
                "via": "declared",
            },
        )

    keys = set(KEY_RE.findall(content))
    for key in keys:
        meta = registry.get(key)
        if not isinstance(meta, dict):
            continue
        document_id = str(meta.get("document_id") or "")
        if document_id == "":
            continue
        matching = next((row for row in rows if row.document_id == document_id), None)
        if matching is None:
            continue
        entry = used.get(document_id)
        if entry is None:
            used[document_id] = {
                "document_id": document_id,
                "title": matching.title,
                "row_number": matching.global_number,
                "via": "cited",
            }
        elif entry["via"] == "declared":
            entry["via"] = "both"

    return list(used.values())


def out_of_scope_keys(content: str, usable: set[str]) -> list[str]:
    """正文引用了本节没给它的编号。返回排序后的列表（稳定，便于断言）。"""
    return sorted({key for key in KEY_RE.findall(content) if key not in usable}, key=lambda item: int(item[1:]))


def write_section(
    *,
    spec: SectionSpec,
    topic: str,
    rows: list[SelectedRow],
    registry: dict[str, dict],
    llm_client=None,
) -> dict:
    """写一节。返回可直接放进 `review.content["sections"]` 的 dict。

    LLM 调用失败**向上抛**（由调用方统一翻译成 502/422）：这一层不吞异常，
    否则会产出一份「五节里有三节是空的」而状态仍是 completed 的综述。
    """
    excerpt = build_excerpt(rows)
    chunks, usable = build_chunks_block(rows, registry)
    system = prompt_store.load("review-section", "system")
    user = prompt_store.load("review-section", "user").format(
        topic=topic,
        heading=spec.heading,
        intent=spec.intent,
        excerpt=excerpt,
        chunks=chunks,
        max_chars=MAX_SECTION_CHARS,
        wants_gaps="是" if spec.wants_gaps else "否",
    )
    payload, model_name = chat_json(
        system=system, user=user, client=llm_client, max_tokens=1800
    )
    content, declared, gaps = parse_section_payload(payload, rows)

    if content == "":
        # 空正文照样占一节：藏掉会让「5 节变 4 节」，而用户不知道少了什么
        content = "资料不足，待补充。"
        logger.warning("分节生成返回空正文：section=%s", spec.key)

    return {
        "key": spec.key,
        "heading": spec.heading,
        "content": content,
        "citations": sorted(set(KEY_RE.findall(content)), key=lambda item: int(item[1:])),
        "used_documents": used_documents(
            content=content, declared=declared, rows=rows, registry=registry
        ),
        "declared_rows": [rows[number - 1].global_number for number in declared],
        "out_of_scope_keys": out_of_scope_keys(content, usable),
        "row_pool": [row.global_number for row in rows],
        "research_gaps": gaps,
        "model": model_name,
    }


def section_prompt_version() -> str:
    return prompt_store.version_of("review-section")
