"""全局研究助理（P8，2026-12-16）。

一个输入框：一句话 → 主控路由 → 第一版只接 3 条（检索 / 问答 / 综述）真跑，
其余指路 `多智能体协作`。每次提问都写一条路由日志（`assistant_routes`）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.assistant import AssistantAnswer, AssistantAskRequest, AssistantRouteItem
from app.services import assistant as assistant_service

router = APIRouter(prefix="/assistant", tags=["全局研究助理（P8）"])


@router.post("/ask", response_model=AssistantAnswer, summary="一句话 → 路由 → 它做了什么")
def ask(
    payload: AssistantAskRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AssistantAnswer:
    """路由到专职 Agent；（若在检索 / 问答 / 综述三条里）执行并返回一张产出卡。

    - 三条支持的路由：`search` → 文献库列表；`qa` → 答案；`review` → 综述详情；
    - 其它 Agent：不执行，返回 `kind=unsupported` 的兜底卡 + 指路 `多智能体协作`；
    - 执行失败也返回 200，`kind=failed` + `text` 里写明原因。
    """
    return AssistantAnswer.model_validate(
        assistant_service.ask(db, user=current_user, task=payload.task)
    )


@router.get("/routes", response_model=list[AssistantRouteItem], summary="我的路由日志（哪句话分给了谁、为什么）")
def routes(
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AssistantRouteItem]:
    """最近 N 条路由记录（只返回自己的）。含没执行的（`supported=false`）。"""
    return [
        AssistantRouteItem.model_validate(item)
        for item in assistant_service.list_routes(db, user=current_user, limit=limit)
    ]
