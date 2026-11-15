"""实验差距分析与参数调整建议（菜单 #6 底部）。

输入是 B05 的对比结果，输出是「差在哪、下一步往哪调」。

三条硬性原则，缺一条这个功能就会变成一本正经地胡说八道：

1. **没有对比数据就不调模型。** 文献里抽不到同指标数值时直接返回
   `skipped=True` 和原因，不花一次模型调用去生成「多试试不同参数」这种废话。
2. **建议必须挂在具体指标和具体差值上。** 提示词明确要求引用传进去的数字，
   模型给不出与输入对应的建议时宁可不给。
3. **结论要标可信度。** 文献值是规则抽取的，可能抽错（如把误差当准确率），
   所以每条建议都带 `confidence`，并在 caveats 里固定写明需人工核对。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.experiment import ExperimentRecord
from app.models.user import User, UserRole
from app.services import experiment_compare
from app.services.llm_json import LLMJsonError, extract_structured

logger = logging.getLogger(__name__)

_INSTRUCTION = (
    "你是材料加工与增材制造方向的实验分析助手。"
    "用户给出自己的一组实验结果，以及从文献中抽取到的同指标数值。\n"
    "请针对「有文献对照」的指标，逐个分析差距并给出下一步的参数调整方向。\n"
    "要求：\n"
    "1. 只针对 payload 里 gap_rows 列出的指标分析，不要引入没有给出的指标；\n"
    "2. gap_analysis 必须引用具体数字（自己的值、文献值、差值），不能只写「存在差距」；\n"
    "3. suggestion 必须可操作，说清「调什么、往哪个方向调」"
    "（例如「提高激光功率至 220–240 W」而不是「优化工艺参数」）；\n"
    "4. 差的指标要改，好的指标也要说明「保持当前水平，注意不要为改善另一指标而牺牲它」；\n"
    "5. 如果某项差距在业界属于正常波动范围（例如 1% 以内），如实说明「差距很小，无需调整」；\n"
    "6. 绝对不要编造 payload 里没有的文献数据、机理结论或具体文献名；\n"
    "7. 每条建议给 confidence：high（差距明显且方向明确）/ medium（方向合理但需试验验证）"
    "/ low（差距小或数据不足，仅供参考）。\n"
    "8. summary 用一到两句话概括整体情况，不要重复逐条内容。"
)

_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "description": "整体结论，1-2 句",
        },
        "items": {
            "type": "array",
            "description": "逐指标的建议，数量与 gap_rows 一致",
            "items": {
                "type": "object",
                "properties": {
                    "metric": {"description": "指标名，必须与 gap_rows 中的一致"},
                    "gap_analysis": {
                        "type": "string",
                        "description": "差距分析，必须引用具体数值",
                    },
                    "suggestion": {
                        "type": "string",
                        "description": "可操作的调整方向",
                    },
                    # confidence 不写 enum：模型偶尔给「中」这种中文值，
                    # 写死 enum 会让整次调用失败，解析层归一化更稳
                    "confidence": {"description": "high / medium / low"},
                },
                "required": ["metric", "gap_analysis", "suggestion"],
            },
        },
    },
    "required": ["summary", "items"],
}

_CONFIDENCE_VALUES = {"high", "medium", "low"}
_CONFIDENCE_ALIASES = {
    "高": "high",
    "中": "medium",
    "低": "low",
    "high": "high",
    "medium": "medium",
    "low": "low",
}


def _norm_confidence(raw: Any) -> str:
    """把模型给的置信度归一到 high/medium/low；认不出按 low（宁保守不夸大）。"""
    text = str(raw or "").strip().lower()
    return _CONFIDENCE_ALIASES.get(text, "low")


def _unit_lookup(record: ExperimentRecord) -> dict[str, str]:
    """指标名 → 单位，用于把数值补成「420 MPa」这种可读形式。"""
    lookup: dict[str, str] = {}
    for m in record.metrics or []:
        name = str(m.get("name", "")).strip()
        unit = str(m.get("unit") or "").strip()
        if name and unit:
            lookup[name] = unit
    return lookup


def _fmt(value: float | None, unit: str) -> str:
    if value is None:
        return "无"
    return f"{value} {unit}".strip() if unit else str(value)


def build_advice(
    db: Session,
    *,
    user: User,
    record: ExperimentRecord,
    document_ids: list[Any] | None = None,
) -> dict[str, Any]:
    """生成差距分析与建议。

    Returns:
        {
          "record_id": str,
          "skipped": bool,          # 无对比数据时为 True，且不调用模型
          "summary": str,
          "items": [ {metric, gap_analysis, suggestion, confidence} ],
          "caveats": [str],
          "compared": {rows, documents}   # 复用的对比结果，前端可一并渲染
        }
    """
    if record.owner_id != user.id and user.role != UserRole.admin:
        raise ApiError(404, "EXPERIMENT_NOT_FOUND", "实验记录不存在")

    compared = experiment_compare.compare(
        db, user=user, record=record, document_ids=document_ids or None
    )

    rows = compared["rows"]
    gap_rows = [r for r in rows if r.get("literature")]

    caveats: list[str] = [
        # 复用 compare 的同一句，避免两处文案不一致；
        # 里面带上了人工逐条校验的准确率（见 experiment_compare.EXTRACTION_ACCURACY），
        # 用户能据此判断要不要采信
        experiment_compare._EXTRACTION_CAVEAT,  # noqa: SLF001
    ]

    # ---- 原则 1：没有对比数据不调模型 ----
    if not gap_rows:
        reason = (
            "文献里没有找到与你实验指标对应的可比数值，因此不做差距分析。"
            "建议先把实验指标名改成文献里的常用叫法（如「相对密度」而不是「致密度」），"
            "或补充有明确数值的文献后再试。"
        )
        logger.info("实验建议跳过：record=%s 无可比行", record.id)
        return {
            "record_id": str(record.id),
            "skipped": True,
            "summary": reason,
            "items": [],
            "caveats": caveats + list(compared.get("notes") or []),
            "compared": compared,
        }

    units = _unit_lookup(record)
    payload_rows = []
    for r in gap_rows:
        unit = units.get(r["metric"], "")
        lit = r.get("literature") or []
        payload_rows.append(
            {
                "metric": r["metric"],
                "mine": _fmt(r.get("mine"), unit),
                "literature_best": _fmt(r.get("literature_best"), unit),
                "delta": _fmt(r.get("delta"), unit),
                "delta_pct": (
                    f"{round(r['delta_pct'], 2)}%"
                    if r.get("delta_pct") is not None
                    else "无"
                ),
                "literature_quotes": [
                    {"value": f"{x['value']} {x['unit']}".strip(), "quote": x["quote"]}
                    for x in lit[:2]
                ],
            }
        )

    no_lit_rows = [
        {"metric": r["metric"], "mine": _fmt(r.get("mine"), units.get(r["metric"], ""))}
        for r in rows
        if not r.get("literature")
    ]

    payload = {
        "实验标题": record.title,
        "工艺条件": record.conditions or {},
        "gap_rows": payload_rows,
        "无文献对照的指标": no_lit_rows,
    }

    try:
        data, model = extract_structured(
            instruction=_INSTRUCTION,
            payload=payload,
            schema=_SCHEMA,
            temperature=0.3,
        )
    except LLMJsonError as exc:
        # 上层翻译成 HTTP 状态码；这里只补上下文，不吞
        logger.warning("实验建议生成失败 record=%s kind=%s", record.id, exc.kind)
        raise

    allowed = {r["metric"] for r in gap_rows}
    items: list[dict[str, Any]] = []
    for raw in data.get("items") or []:
        if not isinstance(raw, dict):
            continue
        metric = str(raw.get("metric", "")).strip()
        # 原则 2：模型编出 payload 里没有的指标就丢掉
        if metric not in allowed:
            logger.info("建议里出现未提供的指标 %r，已丢弃", metric)
            continue
        gap = str(raw.get("gap_analysis", "")).strip()
        sug = str(raw.get("suggestion", "")).strip()
        if not gap or not sug:
            continue
        items.append(
            {
                "metric": metric,
                "gap_analysis": gap,
                "suggestion": sug,
                "confidence": _norm_confidence(raw.get("confidence")),
            }
        )

    if len(items) < len(gap_rows):
        caveats.append(
            f"{len(gap_rows) - len(items)} 项指标模型没有给出建议，"
            "可能是差距不显著或信息不足，请自行判断。"
        )

    if no_lit_rows:
        caveats.append(
            "另有 "
            + "、".join(x["metric"] for x in no_lit_rows)
            + " 未在文献中找到对应数值，未参与分析。"
        )

    summary = str(data.get("summary", "")).strip()
    if not summary:
        summary = "已按各指标差距给出调整方向，具体见下方逐条建议。"

    logger.info(
        "实验建议完成 record=%s model=%s 指标=%d 建议=%d",
        record.id,
        model,
        len(gap_rows),
        len(items),
    )

    return {
        "record_id": str(record.id),
        "skipped": False,
        "summary": summary,
        "items": items,
        "caveats": caveats,
        "compared": compared,
    }
