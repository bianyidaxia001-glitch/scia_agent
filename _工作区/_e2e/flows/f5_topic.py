"""流程 5：选题。按方向生成选题方案，验证「生成结果落库了、能查历史」。

## 为什么这条容易假通过

选题生成是 LLM 输出。模型偶尔返回空列表、或返回一堆 title 但 `reason` 为空，
接口仍然 200。所以不能只看状态码：

- `plans` 必须非空（空列表 = 用户点完看到一个空白页）
- 每条 plan 必须有 `title` **和** `reason`（只有标题的选题没法判断"为什么选它"）
- `batch_id` 必须存在（历史页靠它分组，没有就永远只有「最近一次」）
- `GET /topics/plans` 能查回这一批（生成结果落库了，不是只回显在响应里）

## 一条容易被忽略的：`disclaimer`

选题是模型生成的，必须带免责说明。缺失不是致命，但会在演示时被问
"这是你编的还是模型编的"。所以这里只警告不失败 —— 失败会挡住真正的链路问题。
"""

from __future__ import annotations

NAME = "5 选题"
NEEDS = ["document_id"]

DIRECTION = "审计质量与会计师事务所治理"


def run(ctx) -> None:
    doc_id = ctx.data["document_id"]

    # ---- 5a 生成
    r = ctx.api(
        "POST", "/topics/plan",
        {"direction": DIRECTION, "doc_ids": [doc_id]},
        timeout=600, step="5a 生成选题方案",
    )
    plans = r.get("plans") or []
    ctx.check_not_empty(
        plans, "5a 生成选题方案",
        "plans 为空 —— 用户点「生成选题」会看到一个空白页。"
        f"后端原始返回键：{list(r)}",
    )

    for i, p in enumerate(plans[:5]):
        ctx.check_not_empty(p.get("title"), f"5a 生成选题方案（第 {i + 1} 条）", "title")
        ctx.check_not_empty(
            p.get("reason"), f"5a 生成选题方案（第 {i + 1} 条）",
            f"reason 为空 —— 选题《{(p.get('title') or '')[:20]}》没有「为什么选它」，"
            "用户无法判断，等于只给了个标题",
        )

    batch_id = r.get("batch_id")
    ctx.check_not_empty(batch_id, "5a 生成选题方案",
                        "batch_id 为空 —— 历史页按它分组，没有就查不回这一批")
    ctx.data["batch_id"] = batch_id
    # 交给 runner 收尾清理用（选题方案没有删除接口，只能按 batch_id 直连库删）。
    # **必须在这里记**：清理逻辑绝不按时间猜，只认这个 id —— 猜时间的代价见 runner 的注释。
    ctx.created.setdefault("topic_batch", []).append(batch_id)
    ctx.data["topic_title"] = plans[0].get("title")
    # 方案可能带落库 id（有的批次只回显不落库，id 为 null）。
    # 下游 f6 要用它做 steps:from-plan；没有就由 f6 自己判断跳过那一步。
    if plans[0].get("id"):
        ctx.data["topic_plan_id"] = plans[0]["id"]

    if not r.get("disclaimer"):
        # 只警告，不失败：免责缺失是文案问题，不是链路问题
        ctx.steps.append({"step": "5a-警告", "ms": 0,
                          "status": "disclaimer 为空（模型生成内容应带免责说明）"})

    # ---- 5b 历史里能查回这一批
    hist = ctx.api("GET", "/topics/plans", expect=200, step="5b 查历史选题")
    # 历史可能是 {batches:[...]} 或直接列表，两种都接住
    batches = hist.get("batches") if isinstance(hist, dict) else hist
    ctx.check_not_empty(batches, "5b 查历史选题", "历史批次列表")
    hit = None
    for b in batches:
        bid = b.get("batch_id") or b.get("id")
        if bid == batch_id:
            hit = b
            break
    ctx.check(
        hit is not None, "5b 查历史选题",
        f"历史里找不到刚生成的批次 {batch_id[:8]} —— "
        "生成结果没落库，或者历史接口按别的键分组",
    )
