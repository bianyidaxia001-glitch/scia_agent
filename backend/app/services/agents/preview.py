"""子 Agent 产出的可读摘要（B6-9，2026-12-08）。

## 为什么需要这个模块

多智能体协作的**唯一意义是过程可见** —— 否则它只是个慢一点的单体。

而在这之前，前端每一步只显示「第 2 步 综述 Agent · 1234 ms」，
看不到它产出了什么。想看结果得展开底部那个折叠，
里面是**所有 agent 混在一起的一大坨 JSON** —— 没人会去读。

于是「多智能体」在用户眼里退化成「一个转很久的按钮」。

## 为什么用规则提取而不是让每个 agent 自己写摘要

两种做法都可行：

- **让 agent 自己写**（在 `tools.run_xxx` 的返回里加 `preview` 字段）：
  摘要质量最高，但要改 13 处 + 每处都得想「这段怎么压成一句话」；
  而且新加 agent 时要记得写，忘了就又是「没有产出」。

- **规则提取**（本模块）：一次写完，13 个 agent 全覆盖，
  新 agent 只要返回结构符合上面四类之一就自动有摘要。

选后者。代价是摘要不如手写精炼，但「有东西看」比「精炼」重要得多 ——
用户要的是「这一步干了什么」，不是一篇摘要文。

## 四条提取规则（按优先级）

1. **列表型**：`hits` / `records` / `combinations` / `citations` / `candidates`
   → 取前 3 条，尽量取标题或首句。
2. **长文本**：`answer` / `summary` / `text` / `message` → 前 240 字。
3. **关键指标**：`*_count` / `*_total` / `score_*` / `*_rate`
   → 取前 4 个，中文名 + 值。
4. **交代性说明**：`note` / `caveats` → 原样展示（这类通常是一两句人话）。

四条都没命中时返回空 —— 前端会显示「这一步没有可展示的产出」，
而不是编一段「执行成功」。**没有产出也是信息**：说明这个 agent
只做了副作用（比如写库），不该假装它产出了什么。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: 列表型产出的候选键。按优先级排 —— 同一个结果里有多类时取靠前的。
#:
#: 顺序不是随意的：`hits` 在检索类结果里是主产出，`citations` 在问答里是附证。
#: 取错会让摘要变成「3 条引用」而不是「命中了什么」。
_ITEM_KEYS: tuple[str, ...] = (
    "hits",
    "records",
    "combinations",
    "candidates",
    "citations",
    "items",
)

#: 长文本产出的候选键。
_TEXT_KEYS: tuple[str, ...] = ("answer", "summary", "text", "message", "note")

#: 指标键的判定：这些后缀的数值值得展示。
_METRIC_SUFFIXES: tuple[str, ...] = ("_count", "_total", "_rate")

#: 指标键的判定：这些前缀的数值值得展示。
_METRIC_PREFIXES: tuple[str, ...] = ("score_",)

#: 指标中文名。没收录的直接用原键名 —— 宁可显示英文键，
#: 也不要把「citation_traceable」猜成「引用总数」（猜错比不翻更糟）。
_METRIC_LABELS: dict[str, str] = {
    "hit_count": "命中",
    "count": "条数",
    "document_count": "文献",
    "document_total": "文献总数",
    "chunk_total": "分块总数",
    "chunk_count": "分块",
    "citation_total": "引用总数",
    "citation_count": "引用",
    "citation_traceable": "可溯源引用",
    "traceable_rate": "可溯源率",
    "combination_count": "参数组合",
    "support_count": "支撑证据",
    "items_count": "条目",
    "feedback_total": "反馈",
    "preference_total": "偏好项",
    "audit_total": "审计记录",
    "denied_count": "拒绝次数",
    "failure_count": "失败次数",
    "score_total": "综合分",
    "score_novelty": "新颖度",
    "score_feasibility": "可行性",
    "score_impact": "影响力",
    "score_compliance": "合规性",
    "web_hit_count": "在线命中",
    "insufficient": "资料不足",
    "generation_ms": "生成耗时",
    "latency_ms": "耗时",
}

#: 摘要里最多显示几条列表项。
MAX_ITEMS = 3

#: 长文本最多多少字。
MAX_TEXT_CHARS = 240

#: 最多显示几个指标。
MAX_METRICS = 4


@dataclass(slots=True)
class OutputPreview:
    """一步的可读产出。三个部分都可能是空的。"""

    #: 列表型条目（已提取成短句）
    items: list[str] = field(default_factory=list)
    #: 长文本（已截断）
    text: str = ""
    #: 指标（`("命中", "8")` 这样的键值对，值已格式化成字符串）
    metrics: list[tuple[str, str]] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not self.items and not self.text and not self.metrics

    def as_dict(self) -> dict[str, Any]:
        """转成可以塞进 `steps[]` JSON 的形状。

        `metrics` 用 list 而不是 dict：JSON 对象在 JS 里的键顺序不保证，
        而指标要按声明顺序显示（命中 → 文献 → 分块）。
        """
        return {
            "items": self.items,
            "text": self.text,
            "metrics": [list(pair) for pair in self.metrics],
        }


def _item_to_text(entry: Any) -> str:
    """从一条列表项里抽出一句能读的话。

    ## 取哪个字段

    按「标题 → 名称 → 首句文本」的顺序找。检索命中取 `title`、
    参数组合取 `material` + `design`、引用取 `title` 或 `text` ——
    这三类覆盖了实测的所有形状。

    都找不到时把整条 `str()` 截断：至少能让用户看出「这里有个东西」，
    比整条跳过好（跳过会显示成「没有产出」，那是在说谎）。
    """
    if not isinstance(entry, dict):
        return str(entry)[:80]

    for key in ("title", "name", "label", "material"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:80]

    for key in ("text", "snippet", "abstract", "summary", "design"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:80]

    # 兜底：键名列表本身就是信息（用户能看出这一步产出了什么形状的东西）
    keys = [str(k) for k in entry.keys()][:4]
    return "{" + "、".join(keys) + "}" if keys else "（空条目）"


def _format_metric_value(raw: Any) -> str:
    """指标值格式化。

    只做三件事：
    - `True`/`False` → 是/否（`insufficient: false` 显示成「否」比「false」好读）；
    - 浮点保留一位小数（`0.9333333` → `0.9`）；
    - 其他直接 `str()`。
    """
    if isinstance(raw, bool):
        return "是" if raw else "否"
    if isinstance(raw, float):
        return f"{raw:.1f}"
    return str(raw)


def _collect_items(result: dict[str, Any]) -> list[str]:
    for key in _ITEM_KEYS:
        value = result.get(key)
        if not isinstance(value, list):
            continue
        if not value:
            # 空列表是**有信息量的**（「检索了但没命中」），留一句话
            return [f"{key}：0 条"]
        return [_item_to_text(entry) for entry in value[:MAX_ITEMS]]
    return []


def _collect_text(result: dict[str, Any]) -> str:
    for key in _TEXT_KEYS:
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            text = value.strip()
            if len(text) > MAX_TEXT_CHARS:
                return text[: MAX_TEXT_CHARS - 1].rstrip() + "…"
            return text
    return ""


def _collect_metrics(result: dict[str, Any]) -> list[tuple[str, str]]:
    """挑值得展示的指标。

    ## 为什么排除 `generation_ms` / `latency_ms`

    它们已经在步骤行上显示了（「1234 ms」）。再进指标区是重复占位，
    把真正有用的信息（命中几篇、可溯源率多少）挤出去。
    """
    metrics: list[tuple[str, str]] = []
    for key, value in result.items():
        if key in ("generation_ms", "latency_ms"):
            continue
        # 三条判据任一命中就收：
        #   ① 后缀（`*_count` / `*_total` / `*_rate`）
        #   ② 前缀（`score_*`）
        #   ③ **在中文名表里**
        #
        # 第三条是为了 `insufficient`（布尔）这类「没有计数的形状但值得显示」的字段。
        # 判据是「我给它配了中文名」——配了名字就是我认为它该被看到，
        # 而只按后缀匹配会让那些条目永远出不来（表里的名字成了死代码）。
        if not (
            key.endswith(_METRIC_SUFFIXES)
            or key.startswith(_METRIC_PREFIXES)
            or key == "count"
            or key in _METRIC_LABELS
        ):
            continue
        if isinstance(value, (dict, list)):
            continue
        metrics.append((_METRIC_LABELS.get(key, key), _format_metric_value(value)))
        if len(metrics) >= MAX_METRICS:
            break
    return metrics


def preview_output(result: Any) -> OutputPreview:
    """把一个 agent 的返回结果压成可读摘要。

    ## 为什么入参允许非 dict

    `registry.execute` 的返回类型标注是 `dict`，但 handler 是可插拔的
    （`tools.py` 里的函数由注册表引用）。某个 handler 返回 `str` 或 `None`
    时，这里不该抛异常 —— 那会让整条链在「生成摘要」这一步失败，
    而摘要是展示层的东西，不该有这种权力。
    """
    if not isinstance(result, dict):
        return OutputPreview(text=str(result)[:MAX_TEXT_CHARS] if result else "")

    return OutputPreview(
        items=_collect_items(result),
        text=_collect_text(result),
        metrics=_collect_metrics(result),
    )
