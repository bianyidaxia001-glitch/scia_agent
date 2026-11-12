"""科研选题方案接口（菜单 #1）。"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.errors import ApiError
from app.models.user import User
from app.schemas.topic_plan import TopicPlanRequest, TopicPlanResponse
from app.services import library
from app.services.llm_json import LLMJsonError
from app.services.topic_planning import (
    generate_topic_plans,
    save_plans,
    to_response_item,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/topics", tags=["topics"])

# 单篇摘要送进 prompt 的上限：3 篇 × 1200 字 ≈ 3600 字，可控且够模型判断方向
_MAX_ABSTRACT_CHARS = 1200


def _load_documents(
    db: Session, user: User, raw_ids: list[str]
) -> list[dict[str, Any]]:
    """按用户勾选的文献 id 取材料。

    非法 id、他人的文献、已删除的文献一律跳过——不让单篇失败拖垮整次生成。
    （`library.get_visible` 自带可见范围校验，越权会抛 ApiError(404)。）
    """
    documents: list[dict[str, Any]] = []
    for raw_id in raw_ids:
        try:
            doc_id = uuid.UUID(str(raw_id))
        except (ValueError, AttributeError):
            logger.warning("跳过非法的文献 id：%r", raw_id)
            continue

        try:
            document = library.get_visible(db, user, doc_id)
        except ApiError:
            logger.info("跳过不可见的文献 id：%s", raw_id)
            continue

        documents.append(
            {
                "id": str(document.id),
                "标题": document.title,
                "摘要": (document.abstract or "")[:_MAX_ABSTRACT_CHARS],
                "年份": document.year,
            }
        )
    return documents


@router.post("/plan", response_model=TopicPlanResponse, summary="根据研究方向生成选题方案")
def create_topic_plan(
    payload: TopicPlanRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TopicPlanResponse:
    """输入研究方向，返回 3 个选题方案。

    必须登录：这个接口每次调用都会打一次大模型，不设鉴权等于对外开放额度。
    生成后立刻落库：返回的 id 是数据库真 id，供「选定 / 放弃」与带入实验使用。
    """
    documents = _load_documents(db, current_user, payload.doc_ids)

    try:
        result = generate_topic_plans(
            direction=payload.direction,
            doc_ids=payload.doc_ids,
            documents=documents,
        )
    except LLMJsonError as exc:
        status = {"not_configured": 503, "network": 504}.get(exc.kind, 502)
        raise ApiError(status, "TOPIC_PLAN_FAILED", f"选题方案生成失败：{exc}") from exc

    batch_id, rows = save_plans(
        db,
        owner_id=current_user.id,
        direction=payload.direction,
        plans=result.plans,
        doc_titles={d["id"]: d["标题"] for d in documents},
    )

    return TopicPlanResponse(
        batch_id=str(batch_id),
        plans=[to_response_item(row, item) for row, item in zip(rows, result.plans)],
        disclaimer=result.disclaimer,
    )
