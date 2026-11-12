"""科研选题方案生成（菜单 #1）。

输入研究方向，调用大模型产出 3 个选题方案，每个方案带依据说明。
政策/市场类信息没有真实数据源，属于模型推演，响应里必须带免责标注。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.research import TopicPlan, TopicPlanStatus
from app.schemas.topic_plan import TopicPlanItem, TopicPlanResponse
from app.services.llm_json import LLMJsonError, extract_structured

logger = logging.getLogger(__name__)

_PLAN_COUNT = 3

_INSTRUCTION = (
    f"根据用户给出的研究方向和选中的文献，提出 {_PLAN_COUNT} 个可行的科研选题方案。"
    "每个方案要说明推荐理由，并指出依据来自哪几篇文献。"
    "不要编造文献标题或作者，依据只能引用材料中给出的文献。"
)

_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "plans": {
            "type": "array",
            "minItems": _PLAN_COUNT,
            "maxItems": _PLAN_COUNT,
            "description": f"{_PLAN_COUNT} 个选题方案",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "选题标题"},
                    "reason": {"type": "string", "description": "推荐理由"},
                    "tag": {"type": "string", "description": "领域标签"},
                    "year": {"type": "integer", "description": "相关年份"},
                    "doc_ids": {
                        "type": "array",
                        "description": "依据出处对应的文献 id",
                        "items": {"type": "string"},
                    },
                },
                "required": ["title", "reason", "tag", "doc_ids"],
            },
        }
    },
    "required": ["plans"],
}

DISCLAIMER = "政策与市场信息为模型推演，需人工核实"


def generate_topic_plans(
    *,
    direction: str,
    doc_ids: list[str],
    documents: list[dict[str, Any]] | None = None,
) -> TopicPlanResponse:
    """生成选题方案。

    Args:
        direction: 用户填写的研究方向
        doc_ids: 用户勾选的文献 id
        documents: 文献摘要等上下文，供模型引用作为依据

    Raises:
        LLMJsonError: 大模型未配置 / 网络异常 / 返回结构不合格
    """
    payload: dict[str, Any] = {
        "研究方向": direction,
        "已选文献id": doc_ids,
        "文献材料": documents or [],
    }

    data, model = extract_structured(
        instruction=_INSTRUCTION,
        payload=payload,
        schema=_SCHEMA,
        temperature=0.4,
    )
    logger.info("选题方案生成完成 direction=%s model=%s", direction, model)
    raw_plans = [p for p in data.get("plans", []) if isinstance(p, dict)]
    if not raw_plans or any(not str(p.get("title", "")).strip() for p in raw_plans):
        raise LLMJsonError("模型返回的选题方案缺少标题，请重试", kind="invalid_response")


    plans = [
        TopicPlanItem(
            title=str(item.get("title", "")).strip(),
            reason=str(item.get("reason", "")).strip(),
            tag=str(item.get("tag", "")).strip(),
            year=item.get("year") if isinstance(item.get("year"), int) else None,
            doc_ids=[str(x) for x in item.get("doc_ids", []) if isinstance(x, (str, int))],
        )
        for item in data.get("plans", [])
        if isinstance(item, dict)
    ]

    return TopicPlanResponse(plans=plans, disclaimer=DISCLAIMER)


def save_plans(
    db: Session,
    *,
    owner_id: uuid.UUID,
    direction: str,
    plans: list[TopicPlanItem],
    doc_titles: dict[str, str] | None = None,
) -> tuple[uuid.UUID, list[TopicPlan]]:
    """把本次生成的方案落库，返回 (batch_id, 落库后的记录)。

    为什么要落库：不落库就只有一次性的 HTTP 响应，用户没法「选定 / 放弃」某个方案
    （要 status 持久化），也没法「换一批」之后翻回上一批（要 batch_id 归组），
    更没法把选定的方案带进实验（experiment_records.topic_plan_id 要指向真实 id）。

    同一次生成的 3 条共用 batch_id，seq 从 1 递增决定展示顺序。
    """
    titles = doc_titles or {}
    batch_id = uuid.uuid4()
    generated_at = datetime.now(timezone.utc).isoformat()

    rows: list[TopicPlan] = []
    for seq, item in enumerate(plans, start=1):
        evidence = [
            {
                "document_id": did,
                "title": titles.get(did, ""),
                "chunk_id": None,
                "snippet": "",
            }
            for did in item.doc_ids
        ]

        row = TopicPlan(
            owner_id=owner_id,
            batch_id=batch_id,
            seq=seq,
            research_direction=direction[:500],
            title=item.title[:300],
            summary=item.reason,
            # 三维度在 B03 落地后写入；当前留空，靠 needs_verification 标记「有待核实内容」
            dimensions={},
            evidence=evidence,
            attributes={"tag": item.tag, "year": item.year},
            needs_verification=True,
            status=TopicPlanStatus.generated.value,
            generation_meta={"generated_at": generated_at, "source": "llm"},
        )
        db.add(row)
        rows.append(row)

    db.commit()
    for row in rows:
        db.refresh(row)

    logger.info(
        "选题方案已落库 owner=%s batch=%s 条数=%d", owner_id, batch_id, len(rows)
    )
    return batch_id, rows


def to_response_item(row: TopicPlan, item: TopicPlanItem) -> TopicPlanItem:
    """把落库字段回填到响应项上（id 与 status 用数据库里的真值）。"""
    return item.model_copy(update={"id": str(row.id), "status": row.status})
