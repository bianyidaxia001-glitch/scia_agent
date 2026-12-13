"""流程 4：摘录。写一条文献笔记，验证它真的被存下来、能查回、能跨文献检索。

## 为什么「摘录」值得单独一条

项目里踩过这个坑：阅读摘录**只存 localStorage**，刷新/换设备就没了，
而后端有笔记接口、测试也全过 —— 典型的「做了但接不上」。
所以这条流程的核心不是"能不能创建"，而是：

**写进去之后，从"另一个入口"能不能查到。**

三个入口各验一次：
1. 按文献查（`GET /documents/{id}/notes`）—— 阅读器右侧面板用这个
2. 跨文献查（`GET /library/notes`）—— 「我的全部笔记」页用这个
3. 详情查（`GET /library/notes/{note_id}`）—— 单条详情用这个

只验 1 会漏掉 2 和 3（它们走不同的查询），而"某个入口查不到"正是历史缺陷形态。
"""

from __future__ import annotations

NAME = "4 摘录"
NEEDS = ["document_id"]

CONTENT = "走查摘录：审计合伙人轮换对审计质量的影响主要体现在客户专有知识的流失上。"


def run(ctx) -> None:
    doc_id = ctx.data["document_id"]
    title = f"{ctx.run_tag} 摘录验证"

    # ---- 4a 创建
    note = ctx.api(
        "POST", f"/library/documents/{doc_id}/notes",
        {"content": CONTENT, "title": title},
        expect=(200, 201), step="4a 新建摘录",
    )
    note_id = note.get("id")
    ctx.check_not_empty(note_id, "4a 新建摘录", "返回的 note.id")
    ctx.check(note.get("content") == CONTENT, "4a 新建摘录",
              f"内容被改写：期望 {CONTENT!r}，实际 {note.get('content')!r}")
    ctx.remember("note", note_id)

    # ---- 4b 按文献查（阅读器面板入口）
    by_doc = ctx.api(
        "GET", f"/library/documents/{doc_id}/notes", expect=200, step="4b 按文献查摘录",
    )
    items = by_doc.get("items") if isinstance(by_doc, dict) else by_doc
    ctx.check_not_empty(items, "4b 按文献查摘录", "该文献下的笔记列表")
    found = next((x for x in items if x.get("id") == note_id), None)
    ctx.check(found is not None, "4b 按文献查摘录",
              f"列表里找不到刚创建的笔记（只有 {[str(x.get('id'))[:8] for x in items[:3]]}）")

    # ---- 4c 跨文献查（「我的全部笔记」入口）
    all_notes = ctx.api("GET", "/library/notes?page_size=50", expect=200, step="4c 跨文献查摘录")
    items2 = all_notes.get("items") if isinstance(all_notes, dict) else all_notes
    ctx.check_not_empty(items2, "4c 跨文献查摘录", "全部笔记列表")
    found2 = next((x for x in items2 if x.get("id") == note_id), None)
    ctx.check(found2 is not None, "4c 跨文献查摘录",
              "跨文献列表里找不到刚创建的笔记 —— 两个入口走不同查询，"
              "一个有一个没有就是历史缺陷形态（摘录只存 localStorage 那次）")

    # ---- 4d 单条详情
    one = ctx.api("GET", f"/library/notes/{note_id}", expect=200, step="4d 单条详情")
    ctx.check(one.get("id") == note_id, "4d 单条详情", "id 对不上")
    ctx.check(one.get("content") == CONTENT, "4d 单条详情", "详情里的内容与写入不一致")
    # 引用快照：笔记要能说清"出自哪篇"
    doc_ref = one.get("document_id") or (one.get("document") or {}).get("id")
    ctx.check(doc_ref == doc_id, "4d 单条详情",
              f"详情里没有指向原文献（document_id={doc_ref}），"
              "「这条摘录出自哪篇」就答不上来")
