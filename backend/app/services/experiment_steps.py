"""实验执行步骤（B5-19）。

## 这个模块存在的理由

`experiment_plans` 是「文献里别人怎么做的」，`experiment_records` 是「我实际做的」。
两者之间原本只靠人记：方案写着「扫描速度 800—1300 mm/s」，
到了实验台不知道该按哪个做，做完也说不清是按哪条方案做的。

`build_steps_from_plan` 把方案摊成 5 条可勾的动作，`normalize_steps` 守住两件事：
**完成时间只由服务端写**、**步骤文本不许为空或超长**。

## 为什么不调大模型来「生成步骤」

能生成的只有方案里已有的东西（材料、参数取值、目标性能、证据条数），
拼句子的规则是固定的 —— 用大模型只会引入「它自己加了一个参数」的风险，
而这条链的下一步是照着做实验。方案里没有的，宁可在步骤里写「方案未给出，需人工补齐」。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from app.models.domain import ExperimentPlan

#: 步骤数量上限。50 条已经远超一个实验的真实工序数，
#: 设上限只为挡住「接口被拿来存别的东西」。
MAX_STEPS = 50
#: 单条步骤文本上限，与 `ExperimentStep.text` 的 max_length 一致。
MAX_TEXT = 300

_DIRECTION_LABEL = {
    "higher_better": ("≥", "不低于"),
    "lower_better": ("≤", "不高于"),
}


def _fmt_param(param: dict[str, Any]) -> str:
    """一个参数写成「扫描速度 800—1300 mm/s」。

    取值优先级：`recommended`（区间）→ `most_common`（众数）→ 无。
    两个都没有时只留参数名 —— 不要编一个数字出来。
    """
    name = str(param.get("name") or "").strip()
    if not name:
        return ""
    value = str(param.get("recommended") or param.get("most_common") or "").strip()
    unit = str(param.get("unit") or "").strip()
    if not value:
        return f"{name}（方案未给出取值）"
    return f"{name} {value}{(' ' + unit) if unit else ''}"


def _fmt_target(plan: ExperimentPlan) -> str:
    """目标性能写成「抗拉强度 ≥ 620 MPa」。"""
    prop = (plan.target_property or "").strip() or "目标性能"
    if plan.target_value is None:
        return prop
    op = _DIRECTION_LABEL.get(plan.target_direction, ("", ""))[0]
    value = plan.target_value
    # 620.0 写成 620：目标值是人填的，带小数点反而是噪声
    num = f"{value:g}"
    return f"{prop} {op} {num}".strip()


def _new_step(text: str, note: str | None = None) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex,
        "text": text.strip()[:MAX_TEXT],
        "done": False,
        "done_at": None,
        "note": (note.strip()[:500] if note else None),
    }


def build_steps_from_plan(plan: ExperimentPlan) -> list[dict[str, Any]]:
    """把一条实验方案摊成 5 条执行步骤。

    ## 五步为什么是这五步

    1. **备料** —— 方案限定了材料就照抄，没限定就明确说「按现有条件选」，
       不写「准备 AlSi10Mg」这种方案里没有的东西；
    2. **装调参数** —— 全部参数挤在一条里（一条覆盖一次装调动作）。
       方案没给参数时如实写「方案未给出，需人工补齐」，并把这个事实放进 note；
    3. **试制** —— 不写具体件数。重复次数取决于设备与指标离散度，
       凭空写「3 件」会让人以为那是方案给出的要求；
    4. **测量** —— 目标值存在时带上方向（≥ / ≤），不存在时只写测什么；
    5. **回填与对比** —— 指向「文献对比」这一栏，让闭环落地。
       这是 B5-23 追溯链的下一步，也是唯一能验证「我做出来到底行不行」的地方。

    ## caveat 落在 note 上而不是正文

    正文是「要做什么」，note 是「凭什么这么说」。把「基于文献统计、不是工艺窗口」
    塞进正文会让每条都变得很长，而人扫清单时只看正文。
    """
    combos = plan.combinations if isinstance(plan.combinations, list) else []
    first = combos[0] if combos and isinstance(combos[0], dict) else {}
    raw_params = first.get("parameters") if isinstance(first, dict) else None
    params = [p for p in (raw_params or []) if isinstance(p, dict)]
    param_text = "；".join(t for t in (_fmt_param(p) for p in params) if t)

    support = int(plan.support_count or 0)
    material = (plan.material or "").strip()
    best = str(first.get("source_property_value") or "").strip()

    steps: list[dict[str, Any]] = []

    steps.append(
        _new_step(
            f"准备试样与设备：{material}" if material else "准备试样与设备（方案未限定材料，按现有条件选）",
            f"依据：{support} 个文献证据分块" if support else None,
        )
    )

    if param_text:
        steps.append(
            _new_step(
                f"按推荐区间装调 {len(params)} 项参数：{param_text}",
                "取值来自文献统计，不是工艺窗口；需结合实际设备与试件复核",
            )
        )
    else:
        steps.append(
            _new_step(
                "按方案设定工艺参数（方案未给出具体取值，需人工补齐）",
                "方案里没有参数聚合结果时，不要凭印象填数 —— 先补文献或补方案",
            )
        )

    steps.append(
        _new_step(
            "试制试件，每个参数条件留重复件（后面画误差棒要用）",
            f"方案给出的参数组合：{len(combos)} 组" if combos else None,
        )
    )

    # 中文之间不加空格：`测量 抗拉强度 并回填` 读起来像两个被拆开的短语
    steps.append(_new_step(f"测量{_fmt_target(plan)}，回填到本记录的指标"))

    steps.append(
        _new_step(
            f"到「文献对比」核对与「{best}」的差距"
            if best
            else "到「文献对比」核对与文献最高值的差距",
            "对比只看同指标数值；文本结论不会被当作数值参与比较",
        )
    )

    return steps[:MAX_STEPS]


def normalize_steps(
    incoming: list[dict[str, Any]],
    previous: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """把前端传上来的步骤整理成可落库的形状。

    ## 三件事，顺序不能换

    1. **补 id**：前端手动新增的步骤没有 id，这里补；已有 id 原样保留（它是匹配键）。
    2. **定 `done_at`**：`done` 为真且上一条**不是**已完成 → 现在；上一条已完成 →
       沿用旧时间（用户来回点不会刷新完成时间）；`done` 为假 → 清空。
    3. **裁文本**：去空白、丢空文本、超长截断。

    ## 为什么「沿用旧时间」要按 id 找而不是按位置

    用户删掉中间一条后，后面所有步骤的位置都变了。按位置找会把上一步的完成时间
    安到下一步头上 —— 而界面上完全看不出来，只有一个时间错了。

    ## 为什么时间用 `datetime.now(timezone.utc)`

    与 `models.user.utcnow` 同口径（库里全部是 UTC），由前端按本地时区渲染。
    写本地时间会让「完成时间」在换时区后偏移 —— 而这个字段恰恰是用来回顾
    「我那天到底做了没有」的。

    ## 为什么存的是 ISO 字符串而不是 datetime 对象

    `steps` 是 JSON 列，`json.dumps` 不认识 `datetime` ——
    直接塞对象会在 `db.commit()` 时抛
    `TypeError: Object of type datetime is not JSON serializable`，
    而那时响应已经走到一半。存字符串与库里其它时间字段（`created_at` 等）的
    序列化结果完全一致，前端 `parseApiTime` 也是按 ISO 解析的。
    """
    old_by_id = {
        str(item.get("id")): item
        for item in previous
        if isinstance(item, dict) and item.get("id")
    }
    # `timespec="seconds"`：完成时间精确到秒就够，去掉微秒让 JSON 更短、也更易读
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()

    for item in incoming[:MAX_STEPS]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            # 空文本是被清空的行，不该留在库里（前端允许边输入边保存）
            continue

        step_id = str(item.get("id") or "").strip() or uuid.uuid4().hex
        if step_id in seen:
            # 同一份 payload 里撞 id：换一个，否则前端 v-for 的 key 会重复
            step_id = uuid.uuid4().hex
        seen.add(step_id)

        done = bool(item.get("done"))
        old = old_by_id.get(step_id) or {}
        if not done:
            done_at = None
        elif old.get("done") and old.get("done_at"):
            # 已完成 → 仍完成：保留原时间。用户点开看一眼再关掉不该改历史
            done_at = old["done_at"]
        else:
            done_at = now

        note = item.get("note")
        result.append(
            {
                "id": step_id[:32],
                "text": text[:MAX_TEXT],
                "done": done,
                "done_at": done_at,
                "note": (str(note).strip()[:500] if note else None),
            }
        )

    return result
