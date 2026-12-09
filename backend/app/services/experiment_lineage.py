"""实验记录的来源追溯链（B5-23，2026-12-08）。

## 回答什么问题

「这张图是怎么来的？」—— 一句在答辩、写方法部分、投稿返修时被反复问到的话。

完整链路：

    文献 ──→ 选题方案 ──→ 实验步骤 ──→ 指标 ──→ 对比 ──→ 图 ──→ PPT
             (TopicPlan)   (steps)    (metrics)  (compare) (figure_refs)

每一跳在数据里都有落点，但**散在四张表里**，没有一处能一次答完。
这个模块把链拼起来，返回给前端一个可点击的次序。

## 为什么不在 `ExperimentRead` 里塞

追溯是低频动作（写方法部分、答辩前核对），而 `ExperimentRead` 每次
列表/详情都返回。把它塞进去等于每次读记录都多两次 join —— 为 1% 的场景
付 100% 的代价。

## 不可见的文献如实少给

文献被删、或从 team 改成 private 之后，原主人之外的人都查不到了。
这时**返回的 `documents` 少于 `source_doc_ids` 的条数**，并给一条 note。

不补「（已删除）」占位：用户看到「3 篇里只有 2 篇」才会去查第三篇怎么了；
补个占位标题会让他以为记录还在、只是打不开，反而掩盖了「它真的没了」。
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.research import TopicPlan
from app.models.user import User
from app.schemas.experiment import ExperimentLineage, LineageDocument, LineageFigure
from app.services import experiment as experiment_service
from app.services import library

logger = logging.getLogger(__name__)


def build(
    db: Session, *, user: User, record_id: uuid.UUID
) -> ExperimentLineage:
    """拼出一条实验记录的完整来源链。

    权限：走 `experiment_service.get_visible_record`（admin 可读全部，
    其他人只能读自己的；越权一律 404，不泄露记录存在性）。

    ## 为什么这里必须是 `get_visible_record`（2026-12-09 修）

    原来用的是 `get_record` —— 那是**写**路径的函数，按 owner 严格判定，
    连 admin 都不例外（见它的 docstring：「读路径请用 `get_visible_record`」）。

    后果是一个很难发现的错位：admin 在实验记录列表里能看到别人的记录、
    点开详情也能看（详情用的是 `get_visible_record`），
    但点「来源链」就 404 —— **同一张卡片上，一个按钮能点、一个不能**。

    实测：`/experiment-records/{id}` 返回 200，`/experiment-records/{id}/lineage`
    返回 404 `EXPERIMENT_NOT_FOUND`，同一个 id、同一个账号。

    文献：走 `library.visible_condition` —— 能看到图，不代表能看到它引用的文献。
    """
    record = experiment_service.get_visible_record(db, user=user, record_id=record_id)

    # ---- 图与它们各自的来源 ----
    figures: list[LineageFigure] = []
    wanted_ids: list[str] = []
    seen_ids: set[str] = set()

    for ref in record.figure_refs or []:
        derived = ref.get("derived_from") or {}
        figures.append(
            LineageFigure(
                key=str(ref.get("key") or ""),
                name=str(ref.get("name") or "未命名图片"),
                derived_from=derived,
            )
        )
        for raw in derived.get("source_doc_ids") or []:
            doc_id = str(raw or "").strip()
            if doc_id and doc_id not in seen_ids:
                seen_ids.add(doc_id)
                wanted_ids.append(doc_id)

    # ---- 选题方案与它的支撑文献 ----
    plan: TopicPlan | None = None
    if record.topic_plan_id is not None:
        plan = db.get(TopicPlan, record.topic_plan_id)
        # 方案也要验可见性：`topic_plans` 只有 owner，别人读不到。
        # 与文献不同，这里没有 team/public 的概念 —— 不是自己的就是看不见。
        if plan is not None and plan.owner_id != user.id and user.role != "admin":
            plan = None

        # ## 图里记了文献，就用图里的；一篇都没记才退回方案（不看并集）
        #
        # 「这张图是怎么来的」有两个可能的答案，不能混着给：
        #
        #   · 图里记的 `source_doc_ids` —— 用户出图那次对比实际用的文献，
        #     他可能在对比页手选了 B 和 C，而方案引用的是 A 和 B；
        #   · 方案的 `evidence` —— 上游方案的支撑文献，与这次出图可能无关。
        #
        # 并集会让「追溯」变得没用：用户看到 3 篇，其中 1 篇他出图时根本没看。
        # 所以图里有就只给图里的；老数据（B5-23 之前的图）没有记录时才退回方案，
        # 那至少比「什么都没有」强，且 docstring 里说明了这个不确定性。
        if not wanted_ids and plan is not None:
            for item in plan.evidence or []:
                doc_id = str((item or {}).get("document_id") or "").strip()
                if doc_id and doc_id not in seen_ids:
                    seen_ids.add(doc_id)
                    wanted_ids.append(doc_id)

    # ---- 一次查完文献，并按可见性过滤 ----
    notes: list[str] = []
    documents: list[LineageDocument] = []
    parsed: list[uuid.UUID] = []
    for raw in wanted_ids:
        try:
            parsed.append(uuid.UUID(raw))
        except ValueError:
            # 老数据里可能存了非 UUID（手改、或早期格式）。跳过并提示，
            # 不因为一条脏数据让整条追溯链打不开。
            logger.warning("追溯链里出现非法 document_id：%s", raw)

    if parsed:
        rows = db.scalars(
            select(Document).where(
                Document.id.in_(parsed),
                library.visible_condition(user),
            )
        ).all()
        by_id = {doc.id: doc for doc in rows}
        for doc_uuid in parsed:
            doc = by_id.get(doc_uuid)
            if doc is None:
                continue
            documents.append(
                LineageDocument(
                    id=str(doc.id),
                    title=doc.title,
                    year=doc.year,
                    venue=doc.venue,
                    available=True,
                )
            )

        missing = len(parsed) - len(documents)
        if missing > 0:
            notes.append(
                f"有 {missing} 篇来源文献已不可见（被删除或不在你的可见范围），"
                "所以只列出能打开的"
            )

    if record.topic_plan_id is not None and plan is None:
        notes.append("关联的选题方案已不存在或不属于你，无法显示方案标题")

    if not figures:
        notes.append("这条实验记录还没有图表")

    return ExperimentLineage(
        record_id=str(record.id),
        record_title=record.title,
        status=record.status,
        topic_plan_id=str(record.topic_plan_id) if record.topic_plan_id else None,
        topic_plan_title=plan.title if plan is not None else None,
        documents=documents,
        figures=figures,
        notes=notes,
    )
