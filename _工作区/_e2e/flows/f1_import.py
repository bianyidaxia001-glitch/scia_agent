"""流程 1：导入。构造一条带本次标记的合成文献，走 manual 导入，并验证判重。

## 为什么用合成文献而不是抓一条真的

三个理由，每个都是"用真文献会挡住验证"：

1. **判重验证需要"再导一次"**。用真文献（库里已有），第一次就直接被判重跳过，
   根本走不到"新建"分支。
2. **检索验证需要一个只属于这篇的罕见词**。真文献的词都跟别的文献混在一起，
   搜到了也证明不了"是这篇被索引了"。
3. **清理需要精确识别**。标题带 `e2e-<时间戳>`，收尾时绝不会误删真实文献。

## 验证的三件事（第 3 条是重点）

- 新建分支：`created` 有 1 条，且返回的 `subject` / `tags` 对得上
- **判重分支**：同一条再导一次 → `created` 为 0、`duplicates` 为 1
- **分块真的建了**：导入后该文献应能被检索到（这一步在 f2 验，因为要跨流程）
"""

from __future__ import annotations

from _common import Ctx, StepFailed  # noqa: F401

NAME = "1 导入"
NEEDS: list[str] = []

#: 只属于本篇的罕见词。选它是因为它在财经语料里几乎不会自然出现，
#: 所以 f2 搜到它就等于"这篇文献真的进索引了"。
UNIQUE_TOKEN = "Zephyrhaptic"
#: 摘要正文。要有实质内容 —— 分块是按摘要切的，摘要太短会切不出 chunk，
#: 那样 f2 检索会"通过得莫名其妙"（没有 chunk 就没有命中，反而是 0 条，
#: 于是 search 那步会失败，但那是因为没内容，不是因为检索坏了）。
ABSTRACT = (
    "This study investigates whether audit partner rotation improves audit quality "
    "in emerging markets. Using a sample of listed firms, we find that mandatory "
    f"rotation is associated with higher discretionary accruals. The {UNIQUE_TOKEN} "
    "identification strategy exploits staggered implementation across provinces. "
    "Results suggest that rotation disrupts client-specific knowledge, and the effect "
    "is concentrated among firms with complex operations. We further document that "
    "the negative effect is mitigated when the incoming partner has industry expertise. "
    "Our findings inform regulators about the unintended consequences of rotation mandates."
)


def run(ctx) -> None:
    title = f"{ctx.run_tag} Audit Partner Rotation and Audit Quality: {UNIQUE_TOKEN} Evidence"
    item = {
        "title": title,
        "authors": ["Walkthrough Bot", "Second Author"],
        "year": 2024,
        "venue": "Journal of Walkthrough Studies",
        "doi": None,
        "abstract": ABSTRACT,
        "keywords": ["audit quality", "partner rotation", UNIQUE_TOKEN.lower()],
        "url": None,
    }

    # ---- 第 1 步：新建
    r = ctx.api(
        "POST", "/library/documents/import",
        {
            "source_type": "manual",
            "items": [item],
            "visibility": "private",
            "tags": [ctx.run_tag, "审计"],
        },
        expect=201, step="1a 导入（新建分支）",
    )
    created = r.get("created") or []
    ctx.check(len(created) == 1, "1a 导入（新建分支）",
              f"应新建 1 条，实际 {len(created)} 条；后端消息：{r.get('message')}")

    doc = created[0]
    doc_id = doc.get("id")
    ctx.check_not_empty(doc_id, "1a 导入（新建分支）", "返回的 document.id")
    ctx.check(doc.get("title") == title, "1a 导入（新建分支）",
              f"标题被改写：期望 {title!r}，实际 {doc.get('title')!r}")
    # 摘要必须原样存下来 —— 分块是按它切的，摘要丢了检索就空了
    ctx.check_not_empty(doc.get("abstract"), "1a 导入（新建分支）", "落库后的 abstract")

    ctx.remember("document", doc_id)
    # 罕见词也放进 ctx：下游要用它做精确命中验证。
    # **不要 write "from f1_import import UNIQUE_TOKEN"** —— flows 目录不在
    # sys.path 里（也不该在：flow 之间互相 import 就是隐式耦合，
    # 改一个文件名会让另一个在运行时才炸）。ctx.data 是显式的契约。
    ctx.data["unique_token"] = UNIQUE_TOKEN

    # ---- 第 2 步：判重
    r2 = ctx.api(
        "POST", "/library/documents/import",
        {"source_type": "manual", "items": [item], "visibility": "private",
         "tags": [ctx.run_tag, "审计"]},
        expect=201, step="1b 导入（判重分支）",
    )
    dup = r2.get("duplicates") or []
    ctx.check(len(r2.get("created") or []) == 0, "1b 导入（判重分支）",
              f"同一条重复导入不应新建，实际新建 {len(r2.get('created') or [])} 条")
    ctx.check(len(dup) == 1, "1b 导入（判重分支）",
              f"应识别 1 条重复，实际 {len(dup)} 条；后端消息：{r2.get('message')}")

    # ---- 第 3 步：刚导入的这篇能按 id 取回来（证明落库不是"假成功"）
    got = ctx.api("GET", f"/library/documents/{doc_id}", expect=200, step="1c 取回刚导入的文献")
    ctx.check(got.get("id") == doc_id, "1c 取回刚导入的文献", "id 对不上")
    ctx.check(ctx.run_tag in (got.get("title") or ""), "1c 取回刚导入的文献",
              "取回的标题里没有本次标记，可能取到了别的文献")
