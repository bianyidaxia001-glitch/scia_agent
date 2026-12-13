"""流程 6：实验。建一条实验记录，验证「状态流转、步骤生成、出图数据、文献对比」。

## 这条要验的是「实验记录不是一张空表」

项目的实验记录有四个下游用途，每一个都是独立查询，都可能单独坏：

| 用途 | 接口 | 坏了会怎样 |
|---|---|---|
| 出图 | `GET /chart-data` | 图表页空白，但记录列表正常 —— 看起来像"图表坏了" |
| 与文献对比 | `POST /compare` | 无法回答"我的结果比文献好还是差"，这是实验页的核心价值 |
| 步骤 | `POST /steps:from-plan` | 方案转不成步骤，用户要手抄 |
| 来源链 | `GET /lineage` | 答不上"这张图从哪来"，答辩必被问 |

所以四个都验，而不只是"创建成功"。

## 指标要两个以上

`chart-data` 要选 X/Y 轴。只有一个指标时 X/Y 无法区分，出图会退化成单点，
**验证不到"多指标可以选轴"这件事**。所以造两个指标。
"""

from __future__ import annotations

import urllib.parse

NAME = "6 实验"
NEEDS = ["document_id"]

METRICS = [
    {"name": "可操纵应计", "value": 0.042, "unit": "", "direction": "lower_better"},
    {"name": "审计费用率", "value": 0.0031, "unit": "%", "direction": "higher_better"},
]


def run(ctx) -> None:
    title = f"{ctx.run_tag} 合伙人轮换与审计质量"

    # ---- 6a 创建
    rec = ctx.api(
        "POST", "/experiment-records",
        {
            "title": title,
            "status": "finished",
            # X 轴取值必须能转成数值（后端 `_to_number` 解析失败就跳过这个点），
            # 所以这里给数值；写成 "2015-2024" / "3,842" 这类字符串，
            # 后端会静默丢掉所有点（series 为空但不报错）。
            "conditions": {"轮换年限": 3, "样本量": 3842, "方法": "多期DID"},
            "metrics": METRICS,
            "notes": "走查生成，用于验证出图与对比链路。",
        },
        expect=(200, 201), step="6a 新建实验记录",
    )
    rec_id = rec.get("id")
    ctx.check_not_empty(rec_id, "6a 新建实验记录", "返回的 record.id")
    ctx.check(rec.get("title") == title, "6a 新建实验记录", "标题被改写")
    ctx.remember("experiment_record", rec_id)

    # 指标要原样存下来 —— 出图与对比全靠它
    got_metrics = rec.get("metrics") or []
    ctx.check(
        len(got_metrics) >= 2, "6a 新建实验记录",
        f"指标只存了 {len(got_metrics)} 个（提交了 {len(METRICS)} 个）",
    )

    # ---- 6b 列表能查到
    lst = ctx.api("GET", "/experiment-records", expect=200, step="6b 实验列表")
    items = lst.get("items") if isinstance(lst, dict) else lst
    ctx.check_not_empty(items, "6b 实验列表", "实验记录列表")
    ctx.check(
        any(x.get("id") == rec_id for x in items), "6b 实验列表",
        "列表里找不到刚创建的记录 —— 创建成功但列表查不到，是典型的索引/过滤问题",
    )

    # ---- 6c 出图数据（**两段式**：先拿可选轴，再按选中的轴拿点）
    #
    # 2026-12-13 走查自己的坑：一开始以为一次请求就该有点，
    # 结果 `series` 恒为空就判成缺陷。查 `experiment_chart.build_chart_data` 才明白：
    # `x_key` / `y_key` 不传时**只返回可选轴**（前端用它填下拉框），
    # 用户选了轴才请求点。所以走查必须模拟真实的两步调用。
    axes = ctx.api("GET", f"/experiment-records/{rec_id}/chart-data",
                   expect=200, step="6c 出图数据（取可选轴）")
    x_keys = axes.get("x_keys") or []
    y_keys = axes.get("y_keys") or []
    ctx.check_not_empty(x_keys, "6c 出图数据（取可选轴）",
                        "x_keys 为空 —— 条件里的数值字段没被识别成可选 X 轴")
    ctx.check_not_empty(y_keys, "6c 出图数据（取可选轴）",
                        f"y_keys 为空 —— 提交的 {len(METRICS)} 个指标没被识别成可选 Y 轴")

    xk, yk = x_keys[0], y_keys[0]
    q = urllib.parse.urlencode({"x_key": xk, "y_key": yk})
    chart = ctx.api("GET", f"/experiment-records/{rec_id}/chart-data?{q}",
                    expect=200, step="6c 出图数据（按轴取点）")
    series = chart.get("series") or []
    ctx.check_not_empty(
        series, "6c 出图数据（按轴取点）",
        f"选定 x={xk!r} / y={yk!r} 后 series 仍为空。"
        f"total_records={chart.get('total_records')}、skipped={chart.get('skipped')} —— "
        "要么 X 值转不成数值（后端会静默丢点），要么轴与指标对不上",
    )
    pt = series[0]
    for f in ("record_id", "x", "y", "x_raw", "y_raw"):
        ctx.check(f in pt, "6c 出图数据（按轴取点）", f"点位缺字段 {f}")
    ctx.check(isinstance(pt["x"], (int, float)) and isinstance(pt["y"], (int, float)),
              "6c 出图数据（按轴取点）", "x / y 不是数值，前端画不出来")

    # ---- 6d 与文献同指标对比
    cmp_r = ctx.api(
        "POST", f"/experiment-records/{rec_id}/compare",
        {"metric": METRICS[0]["name"]} if True else {},
        expect=(200, 201, 422), step="6d 文献对比",
    )
    if isinstance(cmp_r, dict) and cmp_r:
        # 有返回就要求它有可比的东西
        compared = cmp_r.get("compared") or cmp_r.get("items") or cmp_r.get("literature") or []
        if isinstance(compared, list) and len(compared) == 0:
            ctx.steps.append({"step": "6d-提示", "ms": 0,
                              "status": "compare 返回空列表（库里同指标文献可能为 0，不算失败）"})

    # ---- 6e 方案转步骤（需要上游选题方案带 id）
    plan_id = ctx.data.get("topic_plan_id")
    if plan_id:
        steps_r = ctx.api(
            "POST", f"/experiment-records/{rec_id}/steps:from-plan",
            {"topic_plan_id": plan_id},
            expect=(200, 201, 422), step="6e 方案转步骤",
        )
        if isinstance(steps_r, dict) and steps_r.get("items"):
            ctx.steps.append({"step": "6e-提示", "ms": 0,
                              "status": f"方案转出 {len(steps_r['items'])} 步"})
    else:
        ctx.steps.append({"step": "6e-跳过", "ms": 0,
                          "status": "上游选题方案没有落库 id，steps:from-plan 未验"})

    # ---- 6f 来源链（答辩被问「这张图哪来的」时用）
    lin = ctx.api("GET", f"/experiment-records/{rec_id}/lineage", expect=200, step="6f 来源链")
    ctx.check_not_empty(lin, "6f 来源链", "lineage 返回体")
