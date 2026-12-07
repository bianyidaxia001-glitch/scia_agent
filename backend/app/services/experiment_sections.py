"""实验记录的结构化区块（B5-20）。

## 这个模块解决什么

一条实验记录原本只有四个平铺字段：`conditions`（键值）、`metrics`（指标列表）、
`figure_refs`（图）、`notes`（一大段自由文本）。真实做实验时，后三样是混在一起写的：

> 「先把功率调到 200W，扫了三遍；第三遍表面有球化，做了金相看孔隙；抗拉 420MPa，
> 比文献低 30；原始数据在 D 盘那个 csv 里。」

研究者需要的是**分层**：目的在概览、操作与参数在过程、数在结果、原始文件在附件。
`sections` 就是这层结构：四个分页、每页若干区块。

## 两类区块：自有内容 vs 系统块

- `text` / `table` **自带内容**，存在 `content` 里；
- `metrics` / `files` **不存内容**，只是「在这里渲染记录自身的 metrics / figure_refs」。

后一条是这个模块最重要的决定。`metrics` 已经被对比页、差距分析、图表回传三处消费；
`figure_refs` 被图表回传与图库引用。若区块里再存一份副本，就出现两个真相：
改了一处另一处不动，而出问题的那天没人知道哪份是准的。

代价是这两类区块**每个分页最多一个**（多放几个也只是重复渲染同一份数据）。

## 为什么在服务端做归一化而不是只信前端

前端可以（也会）传上来半成品：正在编辑的空文本、删了一半的表格行、超长的粘贴内容。
把这些原样落库会在读数时炸（`rows` 里有 `null`、`columns` 比 `rows[0]` 短）。
这里统一收口：补 id、裁长度、对齐表格、丢掉空块、限制总量。
"""

from __future__ import annotations

import uuid
from typing import Any

#: 四个分页。顺序即前端页签顺序。
TABS: tuple[str, ...] = ("overview", "process", "results", "files")

#: 区块类型。`metrics` / `files` 是系统块。
TYPES: tuple[str, ...] = ("text", "table", "metrics", "files")

#: 系统块只能待在自己的分页（指标不可能属于「附件」页）。
SYSTEM_TAB = {"metrics": "results", "files": "files"}

#: 空标题时按类型补的默认名。
DEFAULT_TITLE = {
    "text": "文本",
    "table": "数据表",
    "metrics": "实测指标",
    "files": "图表与文件",
}

MAX_SECTIONS = 24
MAX_TITLE = 60
MAX_TEXT = 20000
MAX_COLUMNS = 8
MAX_ROWS = 200
MAX_CELL = 200


def _clean_cell(value: Any) -> str:
    """单元格统一成字符串并截断。

    `None` 变空串而不是 `"None"` —— 后者会真的显示在表格里，用户以为填坏了。
    """
    if value is None:
        return ""
    return str(value).strip()[:MAX_CELL]


def _normalize_table(content: dict[str, Any]) -> dict[str, Any]:
    """把表格对齐成「每行长度 == 表头长度」。

    ## 为什么要对齐

    `table` 渲染时按 `columns` 建 td，行短了会缺格、行长了会多出没有表头的列。
    两种在界面上都是「最后几列错位」，而数据本身看不出问题 —— 只有对齐了才不会。
    多出来的单元格**丢掉**而不是保留：保留会让「导出 CSV」时列数与表头不符。
    """
    raw_columns = content.get("columns")
    columns = [
        _clean_cell(item) for item in (raw_columns if isinstance(raw_columns, list) else [])
    ][:MAX_COLUMNS]
    # 表头里的空列不删（用户可能刚建好表还没起名），但全空时补一个占位，
    # 否则表格渲染出 0 列，看着像「这个区块坏了」
    if not columns:
        columns = ["列 1"]

    raw_rows = content.get("rows")
    rows: list[list[str]] = []
    for raw in (raw_rows if isinstance(raw_rows, list) else [])[:MAX_ROWS]:
        if not isinstance(raw, list):
            continue
        cells = [_clean_cell(cell) for cell in raw][: len(columns)]
        # 补齐到与表头同长：短行补空串
        cells.extend([""] * (len(columns) - len(cells)))
        # **空行也保留**（2026-12-07 实测改口）：早先这里丢掉整行都空的，
        # 结果是「＋行」之后马上消失 —— 用户点了加行，行却不见了，
        # 看起来像按钮坏了。空行该由导出环节跳过（那时才知道哪些行是有效数据），
        # 不该在写入路径上悄悄删用户刚建的结构。
        rows.append(cells)

    return {"columns": columns, "rows": rows}


def normalize_sections(incoming: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把前端传上来的区块整理成可落库的形状。整份替换语义。"""
    if not isinstance(incoming, list):
        return []

    result: list[dict[str, Any]] = []
    seen_system: set[str] = set()
    seen_ids: set[str] = set()

    for item in incoming[:MAX_SECTIONS]:
        if not isinstance(item, dict):
            continue

        section_type = str(item.get("type") or "text").strip()
        if section_type not in TYPES:
            # 未知类型丢弃而不是回落成 text：回落会把一个表格悄悄变成一坨 JSON 文本
            continue

        tab = str(item.get("tab") or "overview").strip()
        if tab not in TABS:
            tab = "overview"

        # 系统块**强制归位**而不是丢弃：模板里写错 tab 时，
        # 丢掉会让用户失去整个指标区块，而改到正确分页只是位置不同
        fixed_tab = SYSTEM_TAB.get(section_type)
        if fixed_tab is not None:
            tab = fixed_tab
            if section_type in seen_system:
                continue
            seen_system.add(section_type)

        title = str(item.get("title") or "").strip()[:MAX_TITLE]
        if not title:
            title = DEFAULT_TITLE[section_type]

        raw_content = item.get("content")
        content_in = raw_content if isinstance(raw_content, dict) else {}

        if section_type == "text":
            content: dict[str, Any] = {
                "text": str(content_in.get("text") or "").strip()[:MAX_TEXT],
                "columns": [],
                "rows": [],
            }
        elif section_type == "table":
            content = {"text": "", **_normalize_table(content_in)}
        else:
            # 系统块不存内容：存了就是第二份真相（见模块开头）
            content = {"text": "", "columns": [], "rows": []}

        section_id = str(item.get("id") or "").strip()[:32] or uuid.uuid4().hex
        if section_id in seen_ids:
            section_id = uuid.uuid4().hex
        seen_ids.add(section_id)

        result.append(
            {"id": section_id, "tab": tab, "title": title, "type": section_type, "content": content}
        )

    return result


def sections_of_tab(sections: list[dict[str, Any]], tab: str) -> list[dict[str, Any]]:
    """某个分页下的区块（保持原顺序）。"""
    return [item for item in sections if item.get("tab") == tab]
