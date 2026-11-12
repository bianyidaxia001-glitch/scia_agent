"""科研选题方案接口（菜单 #1）。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.models.user import User
from app.schemas.topic_plan import TopicPlanRequest, TopicPlanResponse
from app.services.llm_json import LLMJsonError
from app.services.topic_planning import generate_topic_plans

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/topics", tags=["topics"])


@router.post("/plan", response_model=TopicPlanResponse, summary="根据研究方向生成选题方案")
def create_topic_plan(
    payload: TopicPlanRequest,
    current_user: User = Depends(get_current_user),
) -> TopicPlanResponse:
    """输入研究方向，返回 3 个选题方案。

    必须登录：这个接口每次调用都会打一次大模型，不设鉴权等于对外开放额度。
    """
    try:
        return generate_topic_plans(
            direction=payload.direction,
            doc_ids=payload.doc_ids,
        )
    except LLMJsonError as exc:
        status = {"not_configured": 503, "network": 504}.get(exc.kind, 502)
        raise ApiError(status, "TOPIC_PLAN_FAILED", f"选题方案生成失败：{exc}") from exc
