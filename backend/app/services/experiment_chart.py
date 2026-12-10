"""实验记录 → 可绘图的数值序列（D1）。

## 为什么放在后端而不是前端算

实验的 `conditions` 是**自由键值**，值是字符串（`"200 W"` / `"800 mm/s"` /
`"30 μm"`）。要画图就必须把 `"200 W"` 变成 `200` —— 这个解析只有一套规则时才对，
分散到前端各页各写一遍的话，同一个实验在散点图里是 `200`、在导出 CSV 里是
`NaN`，两个界面各显示一套数，没人知道该信哪个。

## 解析规则与边界

`_to_number()` 只做一件事：从字符串**开头**抠出一个数（允许正负号、小数、
科学计数法），后面的单位忽略。所以：

| 原值 | 结果 | 说明 |
|---|---|---|
| `"200 W"` | 200 | 常见情形 |
| `"800 mm/s"` | 800 | 单位里有 `/` 不影响 |
| `"30 μm"` | 30 | |
| `"0.8"` | 0.8 | |
| `"1.2e-3"` | 0.0012 | |
| `"双层差分（DID）"` | `None` | **不猜**，整条记录从该 X 轴上剔除 |
| `"2009–2023"` | 2009 | 区间取起点 —— 这是**有损**的，界面上要说明 |
| `{"a": 1}` / `[1,2]` | `None` | 非标量一律不解析 |

**绝不「找不到数字就当 0」**。0 是一个合法测量值，用它冒充「解析失败」
会让散点图在原点堆一圈假点，而用户看不出那是失败。

## 为什么 `series` 要带 `record_id` 与 `title`

出图后要存进图库，`chart_spec.series` 里必须能回答「这个点来自哪条实验」——
否则三个月后看图只知道「199.8, 99.2」两个数，不知道是谁测的。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.models.experiment import ExperimentRecord

logger = logging.getLogger(__name__)

#: 从字符串开头抠数字。允许前导空白、正负号、小数、科学计数法。
#: **不用 `search`**：`search` 会从 `"LPBF-200W"` 里抠出 `200`，
#: 而那是个编号不是参数值 —— 画出来的 X 轴看着合理但完全错。
_LEADING_NUMBER = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")


def _to_number(value: Any) -> float | None:
    """把条件值转成数。解析不出来返回 `None`（调用方据此剔除该点）。"""
    if isinstance(value, bool):
        # bool 是 int 的子类，`True` 会变成 1 —— 那不是测量值
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    match = _LEADING_NUMBER.match(value)
    if match is None:
        return None
    try:
        return float(match.group(1))
    except ValueError:  # pragma: no cover - 正则已保证可转
        return None


def condition_keys(records: list[ExperimentRecord]) -> list[str]:
    """所有记录里出现过的条件键，按首次出现顺序。

    顺序按首次出现而不是字母序：用户填条件时通常是「先写最重要的」，
    保持那个顺序让下拉框里的第一项就是他最可能选的。
    """
    seen: dict[str, None] = {}
    for record in records:
        conditions = record.conditions or {}
        if not isinstance(conditions, dict):
            continue
        for key in conditions:
            seen.setdefault(str(key), None)
    return list(seen)


def metric_keys(records: list[ExperimentRecord]) -> list[str]:
    """所有记录里出现过的指标键。同上去重保序。"""
    seen: dict[str, None] = {}
    for record in records:
        metrics = record.metrics_key or {}
        if not isinstance(metrics, dict):
            continue
        for key, value in metrics.items():
            # 只收数值型：`metrics_key` 理论上都是数，但历史数据里可能是字符串
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            seen.setdefault(str(key), None)
    return list(seen)


# --------------------------------------------------------------------------
# 误差线口径（D3）
# --------------------------------------------------------------------------


class ErrorMode:
    """误差线口径。值会进 `chart_spec`，**改名要同步迁移旧图**。"""

    #: 标准差
    sd = "sd"
    #: 均值标准误 = sd / sqrt(n)
    sem = "sem"
    #: 95% 置信区间半宽 ≈ 1.96 × SEM（大样本正态近似）
    ci95 = "ci95"


#: 95% 双侧正态分位数。用固定值而不是查表：
#: 这个近似只在大样本（n ≥ 20）下成立，而那种场合 z 值差别在小数点后第三位，
#: 对图上误差线的长度影响远小于线宽。
_Z95 = 1.96


def error_bar(sd: float | None, n: int | None, mode: str) -> float | None:
    """按口径算出误差线的**半宽**（不是全长）。

    ## 为什么返回 None 而不是 0

    误差线长 0 与「没有误差线」在图上完全不同：前者画一个隐形的点，
    后者根本不画。而 `sd` 为空表示「这个指标没有重复测量」，
    那是没有误差线，不是误差为零。

    ## 为什么不给 sd 一个默认值

    用 0 兜底等于宣称"测了多次且完全一致"，那是**编造数据**。
    科研图里这是最严重的一类错误，比不画误差线严重得多。

    ## n 缺失时的行为

    要求 `sem` / `ci95` 但 n 缺失 → 返回 None（前端会把这两个选项禁用）。
    不退回 SD：用户选的是 SEM，给他 SD 而不说，线会明显偏长，
    而"看起来差不多"的偏差最难发现。
    """
    if sd is None or sd < 0:
        return None
    if mode == ErrorMode.sd:
        return sd
    if n is None or n < 1:
        return None
    sem = sd / (n**0.5)
    if mode == ErrorMode.sem:
        return sem
    if mode == ErrorMode.ci95:
        return _Z95 * sem
    return None


def _metric_dispertion(
    metrics: Any, y_key: str
) -> tuple[float | None, int | None]:
    """从 `metrics` 里取出该指标名的 (sd, n)。取不到就是 (None, None)。"""
    if not isinstance(metrics, list):
        return (None, None)
    for item in metrics:
        if not isinstance(item, dict):
            continue
        if str(item.get("name", "")).strip() != y_key:
            continue
        sd = item.get("sd")
        n = item.get("n")
        sd_value = float(sd) if isinstance(sd, (int, float)) and not isinstance(sd, bool) else None
        n_value = int(n) if isinstance(n, int) and not isinstance(n, bool) else None
        return (sd_value, n_value)
    return (None, None)


def build_series(
    records: list[ExperimentRecord], x_key: str, y_key: str
) -> list[dict[str, Any]]:
    """按 (x_key, y_key) 抽点。两个键都在同一条记录里存在才成点。

    缺任一侧的记录被**静默跳过** —— 这是正确的：用户选「激光功率 × 致密度」，
    而某条记录只填了致密度没填激光功率，它本来就不该出现在这张图上。
    但 `skipped` 计数要返回给调用方（见 `build_chart_data`），
    否则「我明明有五条实验，图上只有两个点」会变成没人解释的怪事。
    """
    series: list[dict[str, Any]] = []
    for record in records:
        conditions = record.conditions if isinstance(record.conditions, dict) else {}
        metrics = record.metrics_key if isinstance(record.metrics_key, dict) else {}

        x_raw = conditions.get(x_key)
        y_raw = metrics.get(y_key)
        x = _to_number(x_raw)
        y = _to_number(y_raw)
        if x is None or y is None:
            continue

        sd, n = _metric_dispertion(record.metrics, y_key)
        series.append(
            {
                "record_id": str(record.id),
                "title": record.title,
                "x": x,
                "y": y,
                # 原始值一并给出：界面上显示「200 W」比「200」更可读，
                # 而且当值是区间（"2009–2023" → 2009）时，
                # 用户能看出这里发生了有损转换
                "x_raw": str(x_raw),
                "y_raw": str(y_raw),
                # D3：离散度原值。误差线半宽由 `error_bar()` 按口径算，
                # 这里只给原始 sd / n —— 让前端切口径时不用重新请求。
                "sd": sd,
                "n": n,
            }
        )
    return series


def build_chart_data(
    records: list[ExperimentRecord], x_key: str | None, y_key: str | None
) -> dict[str, Any]:
    """出图所需的全量信息：可选轴 + 当前选择对应的点。

    `x_key` / `y_key` 为空时只返回可选轴（前端用来填下拉框）。
    """
    x_keys = condition_keys(records)
    y_keys = metric_keys(records)

    payload: dict[str, Any] = {
        "x_keys": x_keys,
        "y_keys": y_keys,
        "series": [],
        "skipped": 0,
        "total_records": len(records),
        # D3：当前 Y 轴上「有几个点带 sd」「有几个还带 n」。
        # 前端靠它决定误差线默认开不开、SEM/CI 选项是否可用 ——
        # 让用户选一个算不出来的口径，再在图上什么都不画，那是最差的反馈。
        "with_sd": 0,
        "with_n": 0,
    }
    if x_key is None or y_key is None or x_key == "" or y_key == "":
        return payload

    series = build_series(records, x_key, y_key)
    payload["series"] = series
    payload["skipped"] = len(records) - len(series)
    payload["with_sd"] = sum(1 for point in series if point["sd"] is not None)
    payload["with_n"] = sum(
        1 for point in series if point["sd"] is not None and point["n"] is not None
    )
    return payload


# --------------------------------------------------------------------------
# 「数据已变」判定（D1）
# --------------------------------------------------------------------------


def _series_signature(points: Any) -> dict[str, tuple[float, float]] | None:
    """把点集压成 `{record_id: (x, y)}`，用于比较。

    用 record_id 做键而不是按顺序比较：顺序会随记录的 `created_at`
    变化（新建一条就会插进中间），按顺序比会把「加了一条实验」误判成
    「原有的点都变了」，而后者会让角标在无关改动后也亮起来。

    任一点缺 `record_id` / 无法转数时返回 `None` —— 表示「快照结构不可识别」，
    调用方据此**不显示角标**（宁可不说，也不能瞎说数据变了）。
    """
    if not isinstance(points, list):
        return None
    signature: dict[str, tuple[float, float]] = {}
    for point in points:
        if not isinstance(point, dict):
            return None
        record_id = point.get("record_id")
        if not isinstance(record_id, str) or record_id == "":
            return None
        try:
            signature[record_id] = (float(point["x"]), float(point["y"]))
        except (KeyError, TypeError, ValueError):
            return None
    return signature


def figure_is_stale(
    figure_spec: Any, records: list[ExperimentRecord]
) -> bool:
    """图的 `chart_spec` 快照与当前实验数据是否已经不一致。

    ## 三种「不算 stale」的情况（都是刻意的）

    1. `chart_spec` 为空 / 结构不可识别 → 返回 False。旧图没有这个字段，
       说它 stale 会让所有历史图都亮角标。
    2. 快照点集为空 → 返回 False。空图本来就是空的，没法更 stale。
    3. **来源记录已删除** → 现有数据里少了那个点，签名不同 → 按 stale 处理。
       这是对的：图上那个点已经无从查证了。

    ## 为什么不比较 `skipped`

    `skipped` 是「有几条记录缺了某个键」。用户新加一条只填了指标的记录时
    `skipped` 会变，但**图上没有任何变化** —— 那种情况下亮角标是误报，
    而误报会让用户学会忽略角标。
    """
    if not isinstance(figure_spec, dict):
        return False
    x_key = figure_spec.get("x_key")
    y_key = figure_spec.get("y_key")
    if not isinstance(x_key, str) or not isinstance(y_key, str):
        return False

    snapshot = _series_signature(figure_spec.get("series"))
    if snapshot is None or len(snapshot) == 0:
        return False

    current = _series_signature(build_series(records, x_key, y_key))
    if current is None:
        return False
    return current != snapshot
