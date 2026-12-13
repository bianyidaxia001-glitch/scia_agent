"""流程 2：检索。用 f1 导入那篇的罕见词去搜，验证「搜到了、而且是它」。

## 为什么用罕见词而不是语义检索

语义检索的"通过"太容易假：搜「审计质量」返回 20 条，全都相关，但你**证明不了
刚导入的那篇在里面**。而 f1 埋了一个只有那篇才有的词（`Zephyrhaptic`），
搜到它就等于：分块建了、索引进去了、命中能回溯到原文位置。

## 验证三件事

- **能搜到**：`total > 0`
- **命中是它**：`items` 里有 `document_id == ctx.data["document_id"]`
- **能回溯**：命中的 `chunk_id` / `char_start` 有值（前端"跳到原文"靠这两个）

## 顺带验中文查询不塌

再跑一次中文查询（`审计质量`）。不要求命中特定文献，只要求
`backend` 有值、`items` 结构完整 —— 因为中文检索是这个项目历史上最容易塌的一环
（简历里那条"中文查询召回为 0"就是这个）。
"""

from __future__ import annotations

NAME = "2 检索"
NEEDS = ["document_id", "unique_token"]


def run(ctx) -> None:
    doc_id = ctx.data["document_id"]
    token = ctx.data["unique_token"]

    # ---- 2a 罕见词精确命中
    r = ctx.api(
        "POST", "/rag/search",
        {"query": token, "limit": 10},
        expect=200, step="2a 检索（罕见词）",
    )
    total = r.get("total") or 0
    ctx.check(total > 0, "2a 检索（罕见词）",
              f"搜「{token}」返回 0 条 —— 刚导入的文献没进检索索引"
              "（可能是分块没建）。result.backend=" + str(r.get("backend")))
    ctx.check_not_empty(r.get("backend"), "2a 检索（罕见词）", "backend 字段（说明用了哪个检索后端）")

    items = r.get("items") or []
    hit = next((x for x in items if x.get("document_id") == doc_id), None)
    ctx.check(
        hit is not None, "2a 检索（罕见词）",
        f"搜到 {total} 条，但都不是刚导入的那篇（id {doc_id[:8]}）。"
        f"实际命中的 document_id：{[str(x.get('document_id'))[:8] for x in items[:5]]}",
    )

    # ---- 2b 命中能回溯到原文位置
    ctx.check_not_empty(hit.get("chunk_id"), "2b 命中可回溯", "chunk_id")
    ctx.check(
        isinstance(hit.get("char_start"), int) and isinstance(hit.get("char_end"), int),
        "2b 命中可回溯", "char_start / char_end 不是整数，前端无法定位到原文",
    )
    ctx.check(
        (hit.get("char_end") or 0) > (hit.get("char_start") or 0),
        "2b 命中可回溯", "char_end <= char_start，位置区间无效",
    )
    ctx.check_not_empty(hit.get("snippet"), "2b 命中可回溯", "snippet（命中片段）")
    ctx.check_not_empty(hit.get("citation_key"), "2b 命中可回溯", "citation_key")

    # ---- 2c 中文查询不塌（只验结构，不验具体命中）
    r2 = ctx.api(
        "POST", "/rag/search",
        {"query": "审计质量", "limit": 5},
        expect=200, step="2c 检索（中文）",
    )
    ctx.check_not_empty(r2.get("backend"), "2c 检索（中文）", "backend 字段")
    ctx.check(isinstance(r2.get("items"), list), "2c 检索（中文）", "items 不是列表")
    if r2.get("items"):
        first = r2["items"][0]
        for field in ("document_id", "document_title", "snippet", "score"):
            ctx.check_not_empty(first.get(field), "2c 检索（中文）", f"命中项缺 {field}")

    # ---- 2d 按研究方向过滤（前端左轴靠这个）
    projects = ctx.api("GET", "/library/projects", expect=200, step="2d 方向过滤")
    items_p = projects.get("items") or []
    ctx.check_not_empty(items_p, "2d 方向过滤", "研究方向列表")
    pid = items_p[0]["id"]
    r3 = ctx.api(
        "POST", "/rag/search",
        {"query": "audit", "project_id": pid, "limit": 5},
        expect=200, step="2d 方向过滤",
    )
    for x in (r3.get("items") or []):
        pass  # 只验能返回；具体归属由 f5 的 doc_ids 覆盖
