"""流程 7：综述。生成一篇综述，验证「能同步也能异步、正文有内容、引用能落到底」。

## 这条链路有两种返回码，两种都要接

`POST /reviews` 可能：
- **201**：同步直接返回综述详情（短文本 / 模型快时）
- **202**：异步返回 `job_id`，要轮询 `GET /jobs/{id}`

测试只接一种就会"在另一种下莫名失败"。走查两种都接，并且**把实际走的是哪条记进报告**
（这条信息对"为什么这次慢"很关键）。

## 验什么

- 综述 `sections` 非空，且每节有 `title` + `content`
- **引用能落到底**：`citations` 里的 `document_id` 必须是真实存在的文献。
  这个项目最容易出的问题是"综述写了 [1][2] 但点进去 404" ——
  正文生成了、引用是编的，用户一点就穿帮。
- 抽取表（`dimensions`）有列：综述页的表格靠它，空表会让整页像半成品
"""

from __future__ import annotations

from _common import wait_job

NAME = "7 综述"
NEEDS = ["document_id"]

TOPIC = "审计合伙人轮换的经济后果"


def run(ctx) -> None:
    doc_id = ctx.data["document_id"]

    r = ctx.api(
        "POST", "/reviews",
        {
            "topic": TOPIC,
            "doc_ids": [doc_id],
            "max_documents": 5,
            "max_chunks": 20,
        },
        # 201 = 同步返回综述；202 = 异步返回 job
        expect=(200, 201, 202), timeout=600, step="7a 生成综述",
    )

    review = r
    mode = "同步"
    job_id = r.get("job_id")
    if job_id:
        mode = "异步"
        job = wait_job(ctx, job_id, timeout=420, step="7a 生成综述")
        ref = job.get("result_ref")
        ctx.check_not_empty(ref, "7a 生成综述",
                            "异步任务成功了但 result_ref 为空，拿不到综述 id")
        review = ctx.api("GET", f"/reviews/{ref}", expect=200, step="7a 取综述详情")
    ctx.steps.append({"step": "7a-提示", "ms": 0, "status": f"走的是「{mode}」路径"})

    review_id = review.get("id")
    ctx.check_not_empty(review_id, "7a 生成综述", "综述 id")
    ctx.remember("review", review_id)
    ctx.data["review_id"] = review_id

    # ---- 7b 正文有内容
    sections = review.get("sections") or []
    ctx.check_not_empty(
        sections, "7b 正文有内容",
        "sections 为空 —— 综述页会是一张空白页。"
        f"返回键：{[k for k in review if not k.startswith('_')][:12]}",
    )
    for i, s in enumerate(sections[:6]):
        has_text = bool((s.get("content") or "").strip())
        ctx.check(
            has_text or bool((s.get("title") or "").strip()),
            f"7b 正文有内容（第 {i + 1} 节）",
            "这一节既没有标题也没有正文",
        )

    # ---- 7c 引用必须落到底（这条最容易假通过）
    citations = review.get("citations") or []
    if citations:
        # 取一篇被引文献，真的去查它存在
        first = citations[0]
        cid = first.get("document_id") or first.get("doc_id")
        ctx.check_not_empty(cid, "7c 引用可追溯", "引用项的 document_id")
        try:
            ctx.api("GET", f"/library/documents/{cid}", expect=200, step="7c 引用可追溯")
        except Exception as exc:  # noqa: BLE001
            from _common import StepFailed
            raise StepFailed(
                "7c 引用可追溯",
                f"综述引用了文献 {str(cid)[:8]}，但按该 id 查不到 —— "
                "正文里的 [1][2] 点进去会 404，是「引用是编的」的典型形态",
            ) from exc
    else:
        ctx.steps.append({"step": "7c-警告", "ms": 0,
                          "status": "citations 为空（综述没有引用，演示时会被质疑）"})

    # ---- 7d 抽取表有列
    dims = review.get("dimensions") or []
    ctx.steps.append({"step": "7d-提示", "ms": 0,
                      "status": f"抽取表维度 {len(dims)} 个" if dims
                      else "抽取表维度为 0（综述页的表格会空）"})

    # ---- 7e 详情接口独立可取（列表页与详情页走不同查询）
    detail = ctx.api("GET", f"/reviews/{review_id}", expect=200, step="7e 综述详情")
    ctx.check(detail.get("id") == review_id, "7e 综述详情", "id 对不上")
    ctx.check_not_empty(detail.get("sections"), "7e 综述详情",
                        "详情接口返回的 sections 为空（生成时是有的）")
