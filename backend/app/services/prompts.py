"""提示词模板（版本化 + 文件热加载，S4-1）。

模板正文在 `backend/app/prompts/*.md`，加载逻辑在 `app.services.prompt_store`。
本模块只剩两件事：

1. **渲染函数**：把检索片段、主题、历史等塞进模板；
2. **旧名字的兼容层**：`prompts.REVIEW_SYSTEM` 这类写法仍然可用，但每次读文件。

## 为什么保留旧名字

`ideas.py` / `qa.py` / `review.py` / `query_expansion.py` 里共 7 处
`prompts.XXX_SYSTEM`。用模块级 `__getattr__`（PEP 562）接住这些访问，
等于**一行调用点都不用改**就拿到热加载；改成函数调用则 7 处都要动，
还要担心测试里 monkeypatch 的老写法。

## 版本号也从文件读

`prompt_version` 会写进综述 / Idea / 问答记录，用于回答「哪一版提示词产出了这份结果」。
版本号写在模板 front-matter 里，改文案时顺手改它；`PROMPT_VERSION` 这类常量名仍可用。

硬约束（写在 system 模板里）：
1. 只能依据提供的片段作答；
2. 每个论断必须标注 [K编号] 来源标记；
3. 资料不足必须显式写「资料不足，待补充」，禁止编造；
4. 只输出 JSON。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.services import prompt_store

if TYPE_CHECKING:  # pragma: no cover - 仅类型引用，避免运行时循环导入
    from app.services.rag import ChunkHit

#: 旧名字 → (任务, 角色)。`version` 是伪角色：从 front-matter 读版本号。
_ALIASES: dict[str, tuple[str, str]] = {
    "REVIEW_SYSTEM": ("review", "system"),
    "REVIEW_USER_TEMPLATE": ("review", "user"),
    "PROMPT_VERSION": ("review", "version"),
    "IDEA_SYSTEM": ("idea", "system"),
    "IDEA_USER_TEMPLATE": ("idea", "user"),
    "IDEA_PROMPT_VERSION": ("idea", "version"),
    "QUERY_EXPANSION_SYSTEM": ("query-expansion", "system"),
    "QUERY_EXPANSION_USER_TEMPLATE": ("query-expansion", "user"),
    "QA_SYSTEM": ("qa", "system"),
    "QA_USER_TEMPLATE": ("qa", "user"),
    "QA_PROMPT_VERSION": ("qa", "version"),
    "QA_TITLE_SYSTEM": ("qa-title", "system"),
    "QA_TITLE_USER_TEMPLATE": ("qa-title", "user"),
    "QA_SEARCH_QUERY_SYSTEM": ("qa-search-query", "system"),
    "QA_SEARCH_QUERY_USER_TEMPLATE": ("qa-search-query", "user"),
    "QA_RESOLVE_REFERENCE_SYSTEM": ("qa-resolve-reference", "system"),
    "QA_RESOLVE_REFERENCE_USER_TEMPLATE": ("qa-resolve-reference", "user"),
}


def __getattr__(name: str) -> str:
    """模块级惰性属性（PEP 562）：`prompts.QA_SYSTEM` 每次读文件。

    只接白名单里的名字，其余照常抛 AttributeError —— 否则 `hasattr` 探测、
    序列化工具的属性遍历会拿到莫名其妙的值。
    """
    target = _ALIASES.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    task, role = target
    if role == "version":
        return prompt_store.version_of(task)
    return prompt_store.load(task, role)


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
    return prompt_store.load("review", "user").format(topic=topic, context=context)


def build_idea_user_prompt(*, topic: str, context: str) -> str:
    """渲染 Idea 生成的用户提示词。"""
    return prompt_store.load("idea", "user").format(topic=topic, context=context)


def build_query_expansion_prompt(*, query: str) -> str:
    """渲染跨语言查询扩展提示词。"""
    return prompt_store.load("query-expansion", "user").format(query=query.strip()[:300])


def build_qa_user_prompt(*, question: str, context: str, history: str = "") -> str:
    """渲染问答助手的用户提示词（history 为最近若干轮的纯文本摘要）。"""
    return prompt_store.load("qa", "user").format(question=question, context=context, history=history)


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


def build_qa_title_prompt(*, question: str, answer: str) -> str:
    """渲染会话标题生成提示词（回答太长时截断，避免浪费上下文）。"""
    return prompt_store.load("qa-title", "user").format(
        question=question.strip()[:300], answer=(answer or "").strip()[:600]
    )


def build_qa_search_query_prompt(*, question: str) -> str:
    """渲染联网检索词改写提示词。"""
    return prompt_store.load("qa-search-query", "user").format(question=question.strip()[:300])


def build_qa_resolve_reference_prompt(*, question: str, history: str) -> str:
    """渲染多轮指代消解提示词。"""
    return prompt_store.load("qa-resolve-reference", "user").format(
        question=question.strip()[:300],
        history=history.strip()[:1200],
    )
