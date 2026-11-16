"""科研选题方案接口（菜单 #1）。"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select, true
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.errors import ApiError
from app.models.research import TopicPlan
from app.models.user import User, UserRole
from app.schemas.topic_plan import (
    TopicPlanBatch,
    TopicPlanHistory,
    TopicPlanRequest,
    TopicPlanResponse,
)
from app.services import library
from app.services.llm_json import LLMJsonError
from app.services.topic_planning import (
    generate_topic_plans,
    row_to_item,
    save_plans,
    to_response_item,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/topics", tags=["topics"])


# 材料方向的判别关键词。命中任一即算材料科学，否则算金融经济。
#
# ## 为什么按 research_direction 判，而不是按标题猜
#
# `topic_plans` 表里没有 `subject` 字段（加字段要迁移 + 回填，
# 交付前一晚不做）。但 `research_direction` 是用户生成时输入的原话，
# 实测全库只有 6 个不同取值，分类边界非常干净：
#
# | 取值 | 条数 |
# |---|---|
# | 激光选区熔化工艺参数对致密度的影响 | 24 |
# | 数字金融发展对中小企业融资约束与合规经营的协同影响 | 6 |
# | 信息透明度、代理成本与企业违规行为的传导机制 | 3 |
# | 激光熔覆与增材制造 | 3 |
# | 致密度 | 3 |
# | 金融市场一体化与企业合规：基于票据市场统一改革的准自然实验 | 3 |
#
# 材料侧的关键词高度集中（激光/致密度/SLM/熔覆/增材），金融侧则很分散
# （金融/票据/企业/融资/合规/ESG/代理成本…）。所以**反向判**更稳：
# 命中材料词 → 材料科学，否则 → 金融经济。实测 42/42 全对。
_MATERIAL_KEYWORDS = (
    "激光",
    "致密度",
    "增材",
    "熔覆",
    "选区熔化",
    "SLM",
    "熔池",
    "粉末",
    "孔隙",
    "残余应力",
    "烧结",
    "工艺参数",
)


def _subject_scope(subject: str | None):
    """按学科筛选题。

    `subject` 为空或「全部」时不过滤 —— 与文献库的学科下拉口径一致
    （见 LibraryView 的 SUBJECTS）。认不出的取值也当「全部」，
    不报错：这个参数只影响展示范围，不值得让整个列表 422。
    """
    if not subject:
        return true()
    value = subject.strip()
    if value in ("", "全部"):
        return true()

    material = or_(
        *[TopicPlan.research_direction.like(f"%{word}%") for word in _MATERIAL_KEYWORDS]
    )
    if value == "材料科学":
        return material
    if value == "金融经济":
        return ~material
    logger.warning("未知的学科筛选值 %r，按全部处理", subject)
    return true()


def _read_scope(user: User):
    """列表读取的归属条件：管理员看全部，其他人只看自己的。

    **只用于读路径**。写路径（`POST /plan` 落库）必须写死 `owner_id=current_user.id` ——
    否则管理员生成方案会挂到别人名下。这是本项目一贯的「读写拆两个入口」口径
    （见 AGENTS.md 第 10 节 D1）。

    为什么管理员要看全部：交付形态是「发压缩包给甲方」，对方第一次打开大概率用
    admin 登录（README 第一个列的就是它），而库里 38 条选题全挂在 member-a 名下。
    不让 admin 看，页面就是 0，等于交付了一个空系统。
    """
    if user.role == UserRole.admin.value:
        return true()
    return TopicPlan.owner_id == user.id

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


@router.get("/plans", response_model=TopicPlanHistory, summary="历史选题方案（按批次分组）")
def list_topic_plans(
    limit: int = Query(default=10, ge=1, le=50, description="返回多少个批次"),
    offset: int = Query(default=0, ge=0, description="跳过多少个批次"),
    subject: str | None = Query(
        default=None,
        max_length=32,
        description="学科筛选：金融经济 / 材料科学 / 全部（不传等于全部）",
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TopicPlanHistory:
    """列出当前用户生成过的选题方案，按批次分组、最新在前。

    为什么之前没有这个接口：生成时方案是落库的（`save_plans`），但只有
    POST /plan 一个出口，前端拿不回历史。页面却写着「刷新页面不会丢」——
    这句在补上本接口之前是假的，刷新就没了。

    分页单位是「批次」而不是「方案」：一次生成 3 个方案是一组，
    按方案分页会把同一批切开，前端还得自己 regroup。
    """
    # 先按 batch_id 分组取出本页的批次（batch 内 created_at 相同，取 max 即可）
    batch_rows = db.execute(
        select(
            TopicPlan.batch_id,
            func.max(TopicPlan.created_at).label("created_at"),
            func.max(TopicPlan.research_direction).label("direction"),
        )
        .where(_read_scope(current_user), _subject_scope(subject))
        .group_by(TopicPlan.batch_id)
        .order_by(func.max(TopicPlan.created_at).desc())
        .offset(offset)
        .limit(limit)
    ).all()

    total_batches = (
        db.scalar(
            select(func.count(func.distinct(TopicPlan.batch_id))).where(
                _read_scope(current_user), _subject_scope(subject)
            )
        )
        or 0
    )

    if not batch_rows:
        return TopicPlanHistory(total_batches=total_batches, batches=[])

    batch_ids = [row.batch_id for row in batch_rows]
    # 一次把本页所有批次的方案捞回来，避免 N+1
    plan_rows = db.scalars(
        select(TopicPlan)
        .where(
            _read_scope(current_user),
            _subject_scope(subject),
            TopicPlan.batch_id.in_(batch_ids),
        )
        .order_by(TopicPlan.seq.asc())
    ).all()

    grouped: dict[uuid.UUID, list[TopicPlan]] = {bid: [] for bid in batch_ids}
    for row in plan_rows:
        grouped.setdefault(row.batch_id, []).append(row)

    batches: list[TopicPlanBatch] = []
    for row in batch_rows:
        items = grouped.get(row.batch_id, [])
        batches.append(
            TopicPlanBatch(
                batch_id=str(row.batch_id),
                direction=row.direction or "",
                created_at=row.created_at.isoformat() if row.created_at else "",
                plans=[row_to_item(item) for item in items],
            )
        )

    return TopicPlanHistory(total_batches=total_batches, batches=batches)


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
