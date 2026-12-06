"""「文献 × 维度」抽取表（B4-1）。

## 为什么把「对比表」换成「抽取表」

原来的 `comparison_table` 由模型自己决定列是什么。实测产出的列头是
「比较维度 / 文献-方法 A / 文献-方法 B」，行是「建模路线」「样本区间」这类
自由发挥的维度 —— 它读起来像表，但回答不了课题组最常问的那句话：
**「这三篇各自用了什么方法、样本多大、结论是什么」**。
因为行的粒度不是文献，列也不固定，没法横向比。

抽取表把两边都钉死：**行 = 文献，列 = 用户配置的维度**（默认 方法/样本/结论/局限）。
换来的代价是「不能自由发挥」，而这里正需要它不发挥。

## 单次调用而不是逐篇调用

10 篇文献逐篇调用 = 10 次请求，一份综述要等两分钟，而且第 7 篇失败就少一行。
单次调用把「哪篇文献对应哪几个 [K] 编号」写进提示词，
再用**结构约束**兜住质量：每个单元格引用的编号必须属于该行文献，
不属于的一律丢弃并标 `unsourced` —— 这个检查是确定性的，不依赖模型自觉。

## 抽取失败不抛异常

抽取表是主视图，但它失败时把整份综述生成搞挂更糟（正文还是可用的）。
所以这里返回 `status="unavailable"` + 原因，由前端如实显示。
**唯一例外**是模型未配置：那种情况正文也生成不出来，交给调用方统一报
`MODEL_NOT_CONFIGURED` —— 这里不重复处理，只是把错误记进表里。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.models.document import Document
from app.services import prompt_store
from app.services.llm import LLMError, chat_json

logger = logging.getLogger(__name__)

#: 引用标记。与 `review.CITATION_RE` 同口径（`[K12]`）；不共用后者只为避免循环导入
#: （`review.py` 要 import 本模块）。
KEY_RE = re.compile(r"\[(K\d+)\]")

#: 默认维度。顺序即表格列的从左到右。
DEFAULT_DIMENSIONS: tuple[str, ...] = ("方法", "样本", "结论", "局限")
MAX_DIMENSIONS = 6
MAX_DIMENSION_CHARS = 12
#: 单元格正文上限。60 字是提示词里的要求，这里留 5 倍余量接住不听话的输出；
#: 再长就不是「表格里的一格」，而是一段没人会读完的文字。
MAX_CELL_CHARS = 300

#: 单元格状态的**唯一词汇表**（前后端与导出共用这一套说法）。
#:
#: `ok` / `not_reported` / `unsourced` 是**抽取**结果；
#: `edited` / `cleared` 是**人工**动作（B4-2）。分两类不是为了分类而分类：
#: 前者说「原文里有什么」，后者说「人不认同原文的结论」。
#: 混成一个 `ok`，读表的人会把人工补的内容当成原文写过的。
CELL_OK = "ok"
CELL_NOT_REPORTED = "not_reported"
CELL_UNSOURCED = "unsourced"
CELL_EDITED = "edited"
CELL_CLEARED = "cleared"

#: 抽取侧的三态（不含人工）。用于判断「是否被改过」与统计口径。
EXTRACTED_STATUSES = frozenset({CELL_OK, CELL_NOT_REPORTED, CELL_UNSOURCED})

#: 「这篇文献没写」的各种说法。提示词要求写「资料不足」，但模型会漂移。
_NOT_REPORTED_MARKERS = ("资料不足", "未提及", "没有提及", "未报告", "未说明", "未涉及", "不详")
_NOT_REPORTED_EXACT = {"无", "—", "-", "N/A", "n/a", "NA", "未知", "不详"}


def normalize_dimensions(raw: list[str] | None) -> list[str]:
    """规整维度：去空白、去重、上限 6 个。空列表回落到默认四项。

    超长/超量由 schema 挡（422），这里只做「同一列写了两遍」这种无害归一 ——
    静默截断维度会让用户以为「我配了 8 列怎么就出 6 列」。
    """
    result: list[str] = []
    for item in raw or []:
        text = str(item).strip()
        if text == "" or text in result:
            continue
        result.append(text)
        if len(result) >= MAX_DIMENSIONS:
            break
    return result or list(DEFAULT_DIMENSIONS)


def _is_not_reported(text: str) -> bool:
    """单元格是否表示「这篇文献没写这个维度」。

    长句里出现「未提及」不算 —— 比如「该文未提及温度场，但给出了应力分布」，
    那是一句有内容的结论，不是空缺。
    """
    bare = text.strip(" 　，,。.;；:：")
    if bare == "":
        return True
    if bare in _NOT_REPORTED_EXACT:
        return True
    return len(bare) <= 8 and any(marker in bare for marker in _NOT_REPORTED_MARKERS)


def _strip_keys(text: str) -> str:
    """去掉正文里的引用标记，角标由前端按 `keys` 单独渲染。

    不去掉的话同一个来源会显示两遍（正文里的 `[K3]` + 右侧角标），
    而且单元格文字里混着编号，读起来像没清干净的草稿。
    """
    cleaned = KEY_RE.sub(" ", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip(" 　，,；;、")


def _parse_cell(raw: Any, *, allowed_keys: set[str]) -> dict:
    """把一个单元格原始值规整成 `{text, keys, invalid_keys, status}`。"""
    text = raw if isinstance(raw, str) else ("" if raw is None else str(raw))
    text = text.strip()

    if _is_not_reported(text):
        return {"text": "", "keys": [], "invalid_keys": [], "status": CELL_NOT_REPORTED}

    cited = KEY_RE.findall(text)
    valid = [key for key in dict.fromkeys(cited) if key in allowed_keys]
    invalid = [key for key in dict.fromkeys(cited) if key not in allowed_keys]

    body = _strip_keys(text)
    if len(body) > MAX_CELL_CHARS:
        body = body[:MAX_CELL_CHARS] + "…"
    if body == "":
        # 整格只有一个越界的编号
        return {"text": "", "keys": [], "invalid_keys": invalid, "status": CELL_UNSOURCED}

    return {
        "text": body,
        "keys": valid,
        # 引用了别的文献（或不存在的）编号：**不静默丢** —— 它说明这一格
        # 的内容很可能来自另一篇，用户需要知道
        "invalid_keys": invalid,
        "status": CELL_OK if valid else CELL_UNSOURCED,
    }


def recount(table: dict) -> dict:
    """重算 `summary`。**任何改动之后都必须调它。**

    不重算的后果是把表读成两个数字互相矛盾：单元格已经人工补齐，
    概览还写着「18 格原文未写」—— 用户会怀疑改动没保存。
    """
    summary = {
        "documents": 0,
        "cells": 0,
        CELL_OK: 0,
        CELL_UNSOURCED: 0,
        CELL_NOT_REPORTED: 0,
        CELL_EDITED: 0,
        CELL_CLEARED: 0,
    }
    for row in table.get("rows") or []:
        if not isinstance(row, dict):
            continue
        summary["documents"] += 1
        cells = row.get("cells")
        if not isinstance(cells, dict):
            continue
        for cell in cells.values():
            if not isinstance(cell, dict):
                continue
            summary["cells"] += 1
            status = str(cell.get("status") or "")
            if status in summary:
                summary[status] += 1
    table["summary"] = summary
    return summary


def _row_note(returned: bool, cells: dict[str, dict]) -> str:
    """这一行为什么不完整（空串 = 正常抽到了内容）。"""
    if not returned:
        return "模型未返回这篇的抽取结果（可能被输出长度截断），可重新生成"
    if all(cell["status"] == CELL_NOT_REPORTED for cell in cells.values()):
        # 这一行的片段只够给出题录（实测真有这种：元数据被当成正文分块）
        return "这篇的可用片段里没有这些维度的具体信息，建议看原文"
    return ""


def _document_key_map(registry: dict[str, dict]) -> dict[str, list[str]]:
    """`document_id → 该文献可用的 [K] 编号`（保持编号顺序）。"""
    mapping: dict[str, list[str]] = {}
    for key, meta in registry.items():
        document_id = str(meta.get("document_id") or "")
        if document_id == "":
            continue
        mapping.setdefault(document_id, []).append(key)
    for keys in mapping.values():
        keys.sort(key=lambda item: int(item[1:]))
    return mapping


def _build_documents_block(
    indexed: list[tuple[int, Document, list[str]]],
) -> str:
    """渲染「编号 → 标题 / 该文献可用编号」清单。"""
    lines: list[str] = []
    for index, document, keys in indexed:
        meta = " · ".join(
            str(item) for item in (document.year, document.venue) if item not in (None, "")
        )
        suffix = f"（{meta}）" if meta else ""
        key_text = "、".join(keys)
        lines.append(f"{index}. {document.title}{suffix} —— 可用编号：{key_text}")
    return "\n".join(lines)


def _build_grouped_context(
    indexed: list[tuple[int, Document, list[str]]], registry: dict[str, dict]
) -> str:
    """按**文献**分组渲染片段，而不是按相关度平铺。

    ## 为什么不能用正文那份 context

    正文要「按相关度排」，抽取要「按文献排」—— 两个需求不同。
    实测用平铺 context 时模型会**串号**：8 篇文献、32 格里 8 格引用了
    别的文献的编号，内容也是别篇的（"缩孔工艺图"填到"过程监测"那行），
    而它自己没觉得有问题。

    分组后每段片段上方就有「文献 N：标题｜可引用编号：K1、K2」，
    对齐成本从「记住 8 组映射」降到「看上一行」。
    """
    blocks: list[str] = []
    for index, document, keys in indexed:
        meta = " · ".join(
            str(item) for item in (document.year, document.venue) if item not in (None, "")
        )
        header = f"### 文献 {index}：{document.title}"
        if meta:
            header += f"（{meta}）"
        header += f"｜可引用编号：{'、'.join(keys)}"
        blocks.append(header)
        for key in keys:
            snippet = str(registry.get(key, {}).get("snippet") or "").strip()
            blocks.append(f"[{key}] {snippet}")
        blocks.append("")
    return "\n".join(blocks).strip()


def _unavailable(dimensions: list[str], reason: str) -> dict:
    return {
        "status": "unavailable",
        "reason": reason,
        "dimensions": dimensions,
        "rows": [],
        "summary": {"documents": 0, "cells": 0, "ok": 0, "unsourced": 0, "not_reported": 0},
        "model": None,
        "prompt_version": prompt_store.version_of("review-extract"),
    }


def extract_table(
    *,
    topic: str,
    documents: list[Document],
    registry: dict[str, dict],
    dimensions: list[str] | None = None,
    context: str = "",
    llm_client=None,
) -> dict:
    """按「文献 × 维度」抽取要点，返回可直接存进 `review.content` 的 dict。

    `documents` 必须与 `registry` 里的 `document_id` 同一批（都来自本次检索）。
    没有可用片段的文献**仍会出现在表里**，整行标 `no_context` ——
    直接把它藏掉会让用户以为「我选了 10 篇怎么只有 8 行」。
    """
    dims = normalize_dimensions(dimensions)
    key_map = _document_key_map(registry)

    indexed: list[tuple[int, Document, list[str]]] = []
    skipped: list[Document] = []
    for document in documents:
        keys = key_map.get(str(document.id), [])
        if keys:
            indexed.append((len(indexed) + 1, document, keys))
        else:
            skipped.append(document)

    if not indexed:
        # 一个片段都没有：不是「抽取失败」，是「没有可抽的东西」
        return _unavailable(dims, "所选文献没有检索到可用于抽取的片段")

    # 抽取用自己的 context：按文献分组（见 _build_grouped_context 的注释）
    grouped_context = _build_grouped_context(indexed, registry)
    try:
        system = prompt_store.load("review-extract", "system")
        user = prompt_store.load("review-extract", "user").format(
            topic=topic,
            dimensions="、".join(dims),
            documents=_build_documents_block(indexed),
            context=grouped_context,
        )
        payload, model_name = chat_json(
            system=system, user=user, client=llm_client, max_tokens=4000
        )
    except LLMError as exc:
        # 不在这一层区分 not_configured：正文那一步会统一报 MODEL_NOT_CONFIGURED，
        # 这里只把原因留在表里，便于事后查「为什么这一份没有表」
        return _unavailable(dims, f"模型调用失败：{exc}")
    except Exception as exc:  # noqa: BLE001 - 抽取失败不该拖垮整份综述
        logger.exception("抽取表失败 topic=%s", topic)
        return _unavailable(dims, f"抽取过程出错：{exc}")

    rows_raw = payload.get("rows")
    if not isinstance(rows_raw, list) or not rows_raw:
        return _unavailable(dims, "模型没有返回可解析的抽取结果")

    # document 编号 → 模型给的单元格集合
    by_index: dict[int, dict] = {}
    for item in rows_raw:
        if not isinstance(item, dict):
            continue
        raw_index = item.get("document")
        try:
            index = int(raw_index)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        cells = item.get("cells")
        if isinstance(cells, dict):
            by_index[index] = cells

    if not by_index:
        return _unavailable(dims, "模型返回的行缺少文献编号，无法对应到具体文献")

    rows: list[dict] = []
    summary = {"documents": 0, "cells": 0, "ok": 0, "unsourced": 0, "not_reported": 0}

    for index, document, keys in indexed:
        allowed = set(keys)
        raw_cells = by_index.get(index, {})
        cells: dict[str, dict] = {}
        for dim in dims:
            cell = _parse_cell(raw_cells.get(dim), allowed_keys=allowed)
            cells[dim] = cell
            summary["cells"] += 1
            summary[cell["status"]] += 1
        rows.append(
            {
                "document_id": str(document.id),
                "document_title": document.title,
                "year": document.year,
                "venue": document.venue,
                "cells": cells,
                # 一行四个「—」必须有个说法。三种情况分开写：
                #   1. 模型压根没返回这篇 → 「模型未返回…」（可能是截断/漏行）
                #   2. 模型返回了、但每格都说资料不足 → 「片段里没有…」（真的没有）
                #   3. 有内容 → 空
                # 混成一句会让用户以为系统漏抽了，于是反复重新生成。
                "note": _row_note(index in by_index, cells),
            }
        )
        summary["documents"] += 1

    for document in skipped:
        cells = {
            dim: {"text": "", "keys": [], "invalid_keys": [], "status": CELL_NOT_REPORTED}
            for dim in dims
        }
        summary["cells"] += len(dims)
        summary["not_reported"] += len(dims)
        rows.append(
            {
                "document_id": str(document.id),
                "document_title": document.title,
                "year": document.year,
                "venue": document.venue,
                "cells": cells,
                "note": "这篇没有检索到与主题相关的片段，无法抽取",
            }
        )
        summary["documents"] += 1

    return {
        "status": "ok",
        "reason": None,
        "dimensions": dims,
        "rows": rows,
        "summary": summary,
        "model": model_name,
        "prompt_version": prompt_store.version_of("review-extract"),
    }
