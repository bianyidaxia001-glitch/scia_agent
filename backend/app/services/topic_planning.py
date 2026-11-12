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

from app.models.research import EvidenceSource, TopicPlan, TopicPlanStatus
from app.schemas.topic_plan import PlanDimension, TopicPlanItem, TopicPlanResponse
from app.services.llm_json import LLMJsonError, extract_structured

logger = logging.getLogger(__name__)

_PLAN_COUNT = 3

_INSTRUCTION = (
    f"根据用户给出的研究方向和选中的文献，提出 {_PLAN_COUNT} 个可行的科研选题方案。\n"
    "每个方案都要包含：\n"
    "1. 标题、推荐理由、领域标签；\n"
    "2. 政策(policy)、市场(market)、社会痛点(social) 三个维度的分析，"
    "每个维度写 2-4 句，放在 text 字段里；\n"
    "3. 每个维度都要给 source：\n"
    "   - 能从这个方案引用的文献里找到支撑，填 literature，并填 document_id；\n"
    "   - 找不到支撑、属于常识推断，填 model_inferred，document_id 留空。\n"
    "政策、市场、社会痛点这三类信息通常不在文献摘要里，"
    "大多数情况应填 model_inferred —— 这是正常的，如实标注即可，不要为了好看硬填 literature。\n"
    "绝对不要编造文献标题、作者或数据。"
)

# 单个维度的结构。三个维度平铺在方案对象上（policy / market / social），
# 不嵌套在 dimensions 里——实测模型对深层嵌套的遵循度很差（会漏 text 或漏整个维度）。
_DIMENSION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "text": {"type": "string", "description": "该维度的分析，2-4 句"},
        "source": {
            "type": "string",
            "enum": ["literature", "model_inferred"],
            "description": "literature=有文献支撑；model_inferred=模型推演",
        },
        "document_id": {
            "type": "string",
            "description": "source=literature 时填引用的文献 id，否则留空字符串",
        },
    },
    "required": ["text", "source"],
}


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
                    # tag 不写 type：模型经常把标签返回成数组（["a","b"]），
                    # 写死 string 会让整次生成校验失败，解析层统一归一化更稳
                    "tag": {"description": "领域标签，1-3 个"},
                    "year": {"type": "integer", "description": "相关年份"},
                    "doc_ids": {
                        "type": "array",
                        "description": "依据出处对应的文献 id",
                        "items": {"type": "string"},
                    },
                    # 三个维度平铺，不嵌套：模型对深层嵌套遵循度差，实测会漏 text 或漏整个维度
                    "policy": _DIMENSION_SCHEMA,
                    "market": _DIMENSION_SCHEMA,
                    "social": _DIMENSION_SCHEMA,
                },
                "required": [
                    "title",
                    "reason",
                    "tag",
                    "doc_ids",
                    "policy",
                    "market",
                    "social",
                ],
            },
        }
    },
    "required": ["plans"],
}

DISCLAIMER = "政策与市场信息为模型推演，需人工核实"

_DIMENSION_KEYS = ("policy", "market", "pain_point")

# 模型可能用中文 key、也可能用 social 指代「社会痛点」（实测它更爱用 social）。
# 这里统一归一化成表里约定的三个英文 key，解析层不依赖模型的用词习惯。
_DIMENSION_KEY_ALIASES: dict[str, str] = {
    "policy": "policy",
    "政策": "policy",
    "政策分析": "policy",
    "market": "market",
    "市场": "market",
    "市场分析": "market",
    "pain_point": "pain_point",
    "painpoint": "pain_point",
    "social": "pain_point",
    "social_pain": "pain_point",
    "社会": "pain_point",
    "社会痛点": "pain_point",
    "社会痛点分析": "pain_point",
}


def _normalize_tag(raw: Any) -> str:
    """模型可能把标签返回成字符串或数组，统一成「；」连接的字符串。"""
    if isinstance(raw, list):
        parts = [str(x).strip() for x in raw if str(x).strip()]
        return "；".join(parts)[:200]
    return str(raw or "").strip()[:200]


def _normalize_dimension_key(raw_key: Any) -> str | None:
    """把模型给的维度 key 归一到 policy / market / pain_point。"""
    if not isinstance(raw_key, str):
        return None
    return _DIMENSION_KEY_ALIASES.get(raw_key.strip().lower())


def _parse_dimensions(
    raw: Any, allowed_doc_ids: set[str]
) -> tuple[dict[str, PlanDimension], bool]:
    """解析三维度，并做防造假校验。

    兼容模型可能给出的多种形态：
    - 标准：{"policy": {"text": "...", "source": "...", "document_id": "..."}}
    - 简化：{"policy": "一段文字"}（value 直接是字符串，按推演处理）
    - 中文 key：{"政策分析": {...}} 或 {"社会痛点": {...}}
    - 平铺：维度直接放在 plan 顶层而不是 dimensions 内（调用方会把整个 item 传进来）

    校验规则：标了 `source=literature` 就必须能指出本次材料里的具体文献 id，
    否则强制降级为 `model_inferred`。模型很容易为了「看起来有依据」乱标 literature，
    一旦标了又没有可追溯的文献，答辩被问「这条哪来的」就答不上来。

    Returns:
        (dimensions, needs_verification)
        needs_verification 为 True 表示含有需人工核实的推演内容，或维度不全。
    """
    dims: dict[str, PlanDimension] = {}
    needs_verify = False

    if not isinstance(raw, dict):
        # 模型完全没给维度，按「全部需要核实」处理，不让它静默通过
        return dims, True

    for raw_key, raw_value in raw.items():
        key = _normalize_dimension_key(raw_key)
        if key is None or key in dims:
            continue

        # 形态 A：value 直接是字符串
        if isinstance(raw_value, str):
            text = raw_value.strip()
            if not text:
                continue
            dims[key] = PlanDimension(text=text, source="model_inferred", document_id=None)
            needs_verify = True
            continue

        # 形态 B：value 是对象
        if not isinstance(raw_value, dict):
            needs_verify = True
            continue

        text = str(raw_value.get("text", "")).strip()
        if not text:
            needs_verify = True
            continue

        source = str(raw_value.get("source", "")).strip().lower()
        doc_id = str(raw_value.get("document_id", "") or "").strip()

        if source == EvidenceSource.literature.value:
            # 防造假：指不出具体文献、或指向不在这批材料里的文献，一律降级
            if not doc_id or doc_id not in allowed_doc_ids:
                logger.warning(
                    "维度 %s 标了 literature 但 document_id=%r 不在本次材料中，降级为推演",
                    key,
                    doc_id,
                )
                source = ""
                doc_id = ""

        if source != EvidenceSource.literature.value:
            dims[key] = PlanDimension(
                text=text, source="model_inferred", document_id=None
            )
            needs_verify = True
        else:
            dims[key] = PlanDimension(text=text, source="literature", document_id=doc_id)

    if len(dims) < len(_DIMENSION_KEYS):
        needs_verify = True

    return dims, needs_verify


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

    # 只有真的进了 prompt 的文献 id，才算「可溯源的依据」
    allowed_doc_ids = {
        str(item.get("id"))
        for item in (documents or [])
        if isinstance(item, dict) and item.get("id")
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


    plans: list[TopicPlanItem] = []
    for item in data.get("plans", []):
        if not isinstance(item, dict):
            continue
        # 兼容模型偶尔把维度平铺在 plan 顶层（不放在 dimensions 里）
        raw_dims = item.get("dimensions")
        if not isinstance(raw_dims, dict) or not raw_dims:
            raw_dims = item
        dims, needs_verify = _parse_dimensions(raw_dims, allowed_doc_ids)
        plans.append(
            TopicPlanItem(
                title=str(item.get("title", "")).strip(),
                reason=str(item.get("reason", "")).strip(),
                tag=_normalize_tag(item.get("tag")),
                year=item.get("year") if isinstance(item.get("year"), int) else None,
                doc_ids=[
                    str(x) for x in item.get("doc_ids", []) if isinstance(x, (str, int))
                ],
                dimensions=dims,
                needs_verification=needs_verify,
            )
        )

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
            # 三维度按 {"policy": {...}, "market": {...}, "pain_point": {...}} 存 JSON，
            # 与 TopicPlan.dimensions 的注释约定一致
            dimensions={
                key: dim.model_dump() for key, dim in item.dimensions.items()
            },
            evidence=evidence,
            attributes={"tag": item.tag, "year": item.year},
            needs_verification=item.needs_verification,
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
