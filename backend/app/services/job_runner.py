"""任务执行器（B2-6，2026-12-04）。

## 它在链路里的位置

```
POST /reviews?async=1 ──▶ enqueue(job) ──▶ BackgroundTasks.add_task(run_job, job.id)
                                              │
                                              ▼
                                        run_job(job_id)
                                        ① 自己开 Session（请求的会话已关）
                                        ② queued → running
                                        ③ 按 kind 找 handler
                                        ④ handler 里做真活儿，报进度
                                        ⑤ succeeded / failed / cancelled
```

## 为什么不用 Celery

演示机没有 Redis（`REDIS_ENABLED` 默认 false），装上等于给每次演示加一个必挂的
依赖。FastAPI 的 `BackgroundTasks` 在单进程 uvicorn 下够 5 个人用。

**它有个真实限制，必须写明白**：进程重启 = 所有 running 任务永远卡在 running。
所以 `run_job` 之外还有一个「启动时扫尾」的入口（`reap_orphans`），
在应用启动时把上次异常退出的 running 任务标成 failed，理由写「服务重启中断」。
不扫尾的后果是前端永远转圈，且用户没法重试（因为同一个 job 是终态）。

## handler 的约定

handler 只做三件事：读 `job.payload`、干活、把结果写进 `job.result_ref`。
它**不负责**改 job.status —— 那是 `run_job` 的事。这样每个 handler 只有一条
成功路径，不用各自记得「成功要置 succeeded」。

handler 抛 `ApiError` → job 记 failed，`error_code` 存 ApiError.code（前端据此
区分「去配置模型」还是「重试」）。抛其它异常 → failed + code=INTERNAL。
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.db.session import SessionLocal
from app.models.job import Job, JobKind, JobStatus
from app.models.matrix import DocMatrix
from app.models.defense import DefenseSet
from app.models.brief import BriefPeriod
from app.models.paper import SectionKind
from app.models.search import KeywordGroup
from app.models.user import User, utcnow
from app.services import achievement as achievement_service
from app.services import achievement_script, script_material
from app.services import briefing
from app.services import ideas as ideas_service
from app.services import matrix as matrix_service
from app.services import defense as defense_service
from app.services import jobs as jobs_service
from app.services import keyword_groups
from app.services.agents import orchestrator
from app.services import paper as paper_service
from app.services import review as review_service

logger = logging.getLogger(__name__)


class JobCancelled(Exception):
    """handler 侧的取消信号。

    与 `review_service.JobCancelled` 是**两个类**，这不是重复：
    前者是「某个具体业务函数被中断」，后者是「任务层收到中断」。tasks 层
    只认自己这个，业务层不用知道 job 的存在。翻译在 `_run_review` 里做。
    """


# ---------------------------------------------------------------------------
# handler：每个 kind 一个
# ---------------------------------------------------------------------------


def _load_actor(db: Session, job: Job) -> User:
    """取任务发起人。用户被删了就没什么可跑的了。"""
    actor = db.get(User, job.owner_id)
    if actor is None:
        raise ApiError(404, "OWNER_NOT_FOUND", "任务发起人已不存在")
    return actor


def _run_review(db: Session, job: Job) -> str:
    """综述生成。返回 review id 字符串。"""
    payload = job.payload or {}
    actor = _load_actor(db, job)

    def on_progress(stage: str, current: int, total: int) -> None:
        jobs_service.advance(db, job, current=current, total=total, stage=stage)

    def on_created(review) -> None:
        # 尽早记下 result_ref：取消时才能把这条空壳删掉
        job.result_ref = str(review.id)
        db.commit()

    def should_cancel() -> bool:
        return jobs_service.check_cancelled(db, job)

    try:
        review = review_service.generate_review(
            db,
            actor=actor,
            topic=payload.get("topic") or "",
            # **必须把 str 还原成 UUID**（2026-12-13 修）。
            #
            # `jobs.payload` 是 JSON，API 层存进去时已 `[str(item) for item in ...]`，
            # 读出来是字符串。而 `rag.select_documents` 会把它交给
            # `library.get_visible` → `db.get(Document, document_id)`，
            # SQLAlchemy 的 UUID 类型处理器对 str 调 `.hex` → AttributeError → 500。
            #
            # 危害范围：**只要用户勾选了文献（doc_ids 非空），「生成综述」必然 500**；
            # 不传 doc_ids 走「按主题选」则正常 —— 所以只测过服务层（传 UUID 对象）
            # 或只测过「不传 doc_ids」的用例都发现不了。
            # 同文件的 `_run_idea` 一直是转过的，这里漏了。
            doc_ids=(
                [uuid.UUID(str(item)) for item in payload["doc_ids"]]
                if payload.get("doc_ids")
                else None
            ),
            tag=payload.get("tag"),
            year=payload.get("year"),
            max_documents=payload.get("max_documents"),
            max_chunks=payload.get("max_chunks"),
            dimensions=payload.get("dimensions") or None,
            on_progress=on_progress,
            on_created=on_created,
            should_cancel=should_cancel,
        )
    except review_service.JobCancelled:
        raise JobCancelled from None
    return str(review.id)


def _run_achievement_script(db: Session, job: Job) -> str:
    """组会讲解稿（B5-25 / B2-7）。返回 `achievement_scripts` 行 id。

    三个阶段都在 `SCRIPT_STAGES` 里，浮窗按 1/3、2/3、3/3 显示。

    **空素材在进模型前就拦住**：`generate_script` 内部也会拦，但那时已经
    报过「2/3 生成讲解稿」，用户会以为模型开始写了才失败 —— 实际是一次
    没必要的调用。提前判空，错得更早也更省。
    """
    payload = job.payload or {}
    actor = _load_actor(db, job)
    stages = achievement_script.SCRIPT_STAGES

    jobs_service.advance(db, job, current=1, total=len(stages), stage=stages[0])

    # 两种素材来源（A5，2026-12-10）：
    # - 用户勾了材料（`material`）→ 按勾选装配，不看成果表；
    # - 没勾 → 走旧路径，从成果看板取。
    # **默认走旧路径**：老前端、脚本、已有测试都不传 material，
    # 行为必须一字不变。
    picked = payload.get("material") or None
    if picked:
        material = script_material.build_from_picks(
            db,
            user=actor,
            record_ids=[uuid.UUID(str(x)) for x in picked.get("experiment_record_ids") or []],
            document_ids=[uuid.UUID(str(x)) for x in picked.get("document_ids") or []],
        )
        items = material  # 只用于下面 covered_count 的口径统一
    else:
        items = achievement_service.list_achievements(
            db,
            actor,
            include_in_ppt=True if payload.get("only_include_in_ppt") else None,
        )
        if not items:
            raise ApiError(
                400,
                "NO_ACHIEVEMENT",
                "还没有可讲的成果。先在成果页添加论文、实验或图表，再来生成讲解稿。",
            )
        material = achievement_script.material_from_achievements(items)

    jobs_service.advance(db, job, current=2, total=len(stages), stage=stages[1])
    try:
        script, highlights, opening, model = achievement_script.generate_script(
            material, focus=payload.get("focus") or ""
        )
    except achievement_script.ScriptError as exc:
        # 统一翻译成 ApiError：job 层才有错误码，前端据此区分
        # 「去配置模型（MODEL_NOT_CONFIGURED）」还是「重试（LLM_CALL_FAILED）」
        raise achievement_script.as_api_error(exc) from exc

    jobs_service.advance(db, job, current=3, total=len(stages), stage=stages[2])
    row = achievement_script.save_script(
        db,
        owner=actor,
        project_id=job.project_id,
        focus=payload.get("focus") or "",
        only_include_in_ppt=bool(payload.get("only_include_in_ppt")),
        script=script,
        highlights=highlights,
        opening=opening,
        model=model,
        covered_count=min(len(material), achievement_script.MAX_ITEMS),
        # A5：这一版是从哪几条材料写的。存快照而不是引用 ——
        # 材料后来被删了，回看这份稿子仍能知道当时的依据。
        sources=script_material.sources_of(material),
    )
    # 尽早把 id 交给 job：取消收尾时靠它定位并删掉这一版（见 _discard_partial_result）
    job.result_ref = str(row.id)
    db.commit()
    return str(row.id)


def _run_paper_batch(db: Session, job: Job) -> str:
    """论文批量生成（B2-7 / B4-15）。返回 draft id 字符串。

    ## 为什么 result_ref 是 draft id 而不是「新建的行」

    这个任务的产出**写在已有的 `paper_sections` 行上**（覆盖正文），
    不存在一条「本次生成的记录」。job 要能指向结果，只能指草稿本身 ——
    前端点「查看结果」就是回到那篇论文。

    ## 为什么 result_meta 必须带失败明细

    「单章失败不中断其余」意味着 `succeeded` 也可能是部分完成。
    失败明细放不进 error（那会把 job 变 failed，已完成的那几章就白显示了），
    所以走 `result_meta`（迁移 0026）。

    ## 取消

    每章之间检查一次（见 `paper_service.generate_all`）。已生成的章**保留**：
    回滚等于把用户原来手写的内容也一起还原，而快照只在前端，后端反推不安全。
    """
    payload = job.payload or {}
    actor = _load_actor(db, job)

    draft_id = payload.get("draft_id")
    if not draft_id:
        raise ApiError(400, "NO_DRAFT", "任务缺少 draft_id，属于实现缺陷，请反馈")
    try:
        draft_uuid = uuid.UUID(str(draft_id))
    except ValueError as exc:
        raise ApiError(400, "NO_DRAFT", "draft_id 不是合法 UUID") from exc

    # 归属校验在 service 里（不是本人的草稿一律 404）
    draft = paper_service.get_owned_draft(db, draft_uuid, actor)

    raw_kinds = payload.get("include_sections") or []
    kinds: list = []
    for item in raw_kinds:
        try:
            kinds.append(SectionKind(str(item)))
        except ValueError as exc:
            raise ApiError(400, "BAD_SECTION", f"未知章节：{item}") from exc
    if not kinds:
        kinds = list(paper_service.GENERATABLE_ORDER)

    def on_progress(stage: str, current: int, total: int) -> None:
        jobs_service.advance(db, job, current=current, total=total, stage=stage)

    def should_cancel() -> bool:
        return jobs_service.check_cancelled(db, job)

    try:
        generated, failed = paper_service.generate_all(
            db,
            actor,
            draft,
            kinds=kinds,
            instruction=payload.get("instruction"),
            document_ids=[
                uuid.UUID(str(item)) for item in payload.get("document_ids") or []
            ],
            on_progress=on_progress,
            should_cancel=should_cancel,
        )
    except paper_service.GenerationCancelled:
        raise JobCancelled from None

    # 失败明细落 job.result_meta（迁移 0026）。**直接写 job 行**而不是给 handler
    # 加第二个返回值：只有这一种 kind 需要摘要，改签名会让另外几个 handler
    # 白背一个用不上的参数。写完必须 commit —— 后面 transition 成功时只补
    # result_ref，不会再提交这次改动（同一 session，commit 是唯一的落盘点）。
    job.result_meta = {
        "generated": len(generated),
        "failed": failed,
        "sections": [item[0].section_kind for item in generated],
    }
    db.commit()
    return str(draft.id)


def _run_brief(db: Session, job: Job) -> str:
    """文献简报（B2-7）。返回 brief id 字符串。

    ## 这个 kind 是「同步为主」的

    它不调大模型（候选来自 `search_hits`，推荐理由规则拼），实测 10–80ms。
    接进 job 的**目的是历史可查**（`GET /jobs?kind=brief`），不是为了异步 ——
    所以接口默认同步建 job 并当场跑完，返回 201 + 简报详情，前端零改动。
    `?async=true` 也支持（口径统一），只是目前没有场景需要它。

    ## 为什么没有 request

    审计里的 `request` 用来记 IP / UA。后台任务没有原始请求对象，
    只能记 `request=None` —— 这是**有意的降级**：审计仍写 actor、target、
    明细（组名 / 条数 / 耗时），丢的只有来源 IP。反过来为了记 IP 而放弃
    job 历史，是更差的取舍。
    """
    payload = job.payload or {}
    actor = _load_actor(db, job)

    group = None
    group_id = payload.get("group_id")
    if group_id:
        group = db.get(KeywordGroup, uuid.UUID(str(group_id)))
        if group is None or not keyword_groups.is_visible(actor, group):
            raise ApiError(404, "KEYWORD_GROUP_NOT_FOUND", "关键词组不存在")

    def on_progress(stage: str, current: int, total: int) -> None:
        jobs_service.advance(db, job, current=current, total=total, stage=stage)

    try:
        period = BriefPeriod(str(payload.get("period") or BriefPeriod.manual.value))
    except ValueError as exc:
        raise ApiError(400, "BAD_PERIOD", f"未知简报周期：{payload.get('period')}") from exc

    brief = briefing.generate_brief(
        db,
        actor=actor,
        group=group,
        period=period,
        lookback_hours=payload.get("lookback_hours"),
        max_items=payload.get("max_items"),
        min_score=payload.get("min_score"),
        request=None,
        on_progress=on_progress,
    )
    # 尽早记 result_ref：取消收尾时靠它定位并删掉这条草稿（见 _discard_partial_result）
    job.result_ref = str(brief.id)
    db.commit()
    return str(brief.id)


def _run_idea(db: Session, job: Job) -> str:
    """研究方案（IDR / Idea）生成（B2-7）。返回 idea id 字符串。

    ## 为什么和综述几乎一样，还是要单独写一份

    IDEA 的失败语义不同：`_fail` 会**故意保留**那一行（status=archived +
    error=原因），用户在列表里能看到「上次为什么没生成出来」。
    综述失败是删行，IDEA 失败是留行 —— 这个差异写在 `_discard_partial_result`
    的 idea 分支里（只删「取消」，不删「失败」）。

    ## 为什么必须有 on_created

    `generate_idea` 在建行之后才调模型，而 `_fail` 要往那一行写原因。
    没有回调的话，job 不知道这行 id，取消时既定位不到、也删不掉，
    列表里就多一条永远空白的「研究方案：xxx」。
    """
    payload = job.payload or {}
    actor = _load_actor(db, job)

    def on_progress(stage: str, current: int, total: int) -> None:
        jobs_service.advance(db, job, current=current, total=total, stage=stage)

    def on_created(idea) -> None:
        # 尽早记 result_ref：取消时才能把这行空壳删掉
        job.result_ref = str(idea.id)
        db.commit()

    def should_cancel() -> bool:
        return jobs_service.check_cancelled(db, job)

    doc_ids = payload.get("doc_ids") or None
    try:
        idea = ideas_service.generate_idea(
            db,
            actor=actor,
            topic=payload.get("topic") or "",
            doc_ids=[uuid.UUID(str(item)) for item in doc_ids] if doc_ids else None,
            tag=payload.get("tag"),
            year=payload.get("year"),
            category=payload.get("category"),
            max_documents=payload.get("max_documents"),
            max_chunks=payload.get("max_chunks"),
            request=None,
            on_progress=on_progress,
            on_created=on_created,
            should_cancel=should_cancel,
        )
    except ideas_service.GenerationCancelled:
        raise JobCancelled from None
    return str(idea.id)


def _run_agent_chain(db: Session, job: Job) -> str:
    """多智能体协作（B2-7）。返回 AgentRun id 字符串。

    ## 为什么取消也要落一条 run

    这个任务的产物是**过程记录**（`steps`：每步哪个 Agent、耗时、错误）。
    取消时把整条 run 删掉，用户就永远不知道「它跑到第几步、结果在哪」——
    而那正是 B6-9 说的「多智能体唯一意义是过程可见」。
    所以取消时**照常落 run**，只是 `status=failed` + `error=已取消`，
    并保留已完成的 `steps`。

    ## 进度为什么先报 total

    链长由入参或主控路由决定，**规划之前不知道**。没有 `on_plan` 的话
    进度条会从 `0/0` 直接跳到 `1/3`（浮窗先显示「准备中」再突然有分母），
    看起来像卡了一下。
    """
    payload = job.payload or {}
    actor = _load_actor(db, job)

    def on_plan(plan: list[str], reason: str) -> None:
        # total 改成真实步数；stage 用「已规划」而不是「正在执行」——
        # 规划完到第一步开始之间有个空档，不写清会和「卡住」混在一起
        jobs_service.advance(
            db,
            job,
            current=0,
            total=len(plan),
            stage=f"已规划 {len(plan)} 步：{reason}"[:64],
        )

    def on_progress(stage: str, current: int, total: int) -> None:
        jobs_service.advance(db, job, current=current, total=total, stage=stage)

    def should_cancel() -> bool:
        return jobs_service.check_cancelled(db, job)

    try:
        run = orchestrator.run_task(
            db,
            actor=actor,
            task=payload.get("task") or "",
            agent=payload.get("agent"),
            params=payload.get("params") or {},
            chain=payload.get("chain") or None,
            on_plan=on_plan,
            on_progress=on_progress,
            should_cancel=should_cancel,
        )
    except orchestrator.GenerationCancelled as exc:
        # 取消也要留过程记录（见 docstring）：把已完成的步骤落成一条 failed run
        _save_cancelled_run(db, actor=actor, job=job, task=payload.get("task") or "", reason=str(exc))
        raise JobCancelled from None
    return str(run.id)


def _save_cancelled_run(
    db: Session, *, actor, job: Job, task: str, reason: str
) -> None:
    """取消时补一条「跑到一半」的 run。

    `run_task` 是抛异常退出的，没走到 `db.add(run)`；但它内部的 `steps`
    也在局部变量里，取不出来。所以这里只能记一条**最小可用**的记录：
    任务内容 + 取消原因 + 时间。**不伪造步骤** —— 编一串「第 1 步成功」
    比没有记录更糟（用户会以为真的跑过）。
    """
    from app.models.agent import AgentRun, AgentRunStatus

    run = AgentRun(
        user_id=actor.id,
        task=task,
        agent=(job.payload or {}).get("agent") or "auto",
        route_reason="用户取消",
        status=AgentRunStatus.failed.value,
        steps=[],
        result=None,
        answer=None,
        error=reason,
        model=None,
        duration_ms=0,
    )
    db.add(run)
    db.commit()
    job.result_ref = str(run.id)
    db.commit()


def _run_matrix(db: Session, job: Job) -> str:
    """文献矩阵（P1，2026-12-16）。返回 matrix id 字符串。

    Matrix 行在 API 层就建好了（空壳 + 题录），这里只负责填格 ——
    与其它 kind 不同：它们都是「干完才建行」，矩阵是「先建行、后填格」，
    因为列表里要立刻能看到一条「生成中」，用户才知道刚才那一下没白点。

    失败时 `fill_matrix` 自己把 `matrix.status` 记成 failed + error 并 re-raise；
    行**留着**（同 idea 口径）—— 用户在列表里能看到「哪一份失败了、为什么」。
    """
    payload = job.payload or {}
    matrix_id = payload.get("matrix_id")
    if not matrix_id:
        raise ApiError(500, "MATRIX_ID_MISSING", "任务缺少 matrix_id")
    matrix = db.get(DocMatrix, uuid.UUID(str(matrix_id)))
    if matrix is None:
        raise ApiError(404, "MATRIX_NOT_FOUND", "矩阵不存在")
    if job.result_ref is None:
        job.result_ref = str(matrix.id)
        db.commit()
    jobs_service.advance(db, job, current=1, total=2, stage="正在抽取各篇摘要")
    matrix_service.fill_matrix(db, matrix)
    jobs_service.advance(db, job, current=2, total=2, stage="完成")
    return str(matrix.id)


def _run_defense(db: Session, job: Job) -> str:
    """答辩模拟（P2，2026-12-16）。返回 defense_set id 字符串。

    与 `_run_matrix` 同构：行在 API 层就建好了（空壳），这里只填问题。
    失败时 `fill_defense` 自己把 `status` 记成 failed + error 并 re-raise；
    行留着（用户能看到「哪一份失败了、为什么」）。
    """
    payload = job.payload or {}
    defense_id = payload.get("defense_id")
    if not defense_id:
        raise ApiError(500, "DEFENSE_ID_MISSING", "任务缺少 defense_id")
    defense_set = db.get(DefenseSet, uuid.UUID(str(defense_id)))
    if defense_set is None:
        raise ApiError(404, "DEFENSE_NOT_FOUND", "答辩模拟不存在")
    if job.result_ref is None:
        job.result_ref = str(defense_set.id)
        db.commit()
    jobs_service.advance(db, job, current=1, total=2, stage="正在推演答辩问题")
    defense_service.fill_defense(db, defense_set)
    jobs_service.advance(db, job, current=2, total=2, stage="完成")
    return str(defense_set.id)


#: kind → handler。没实现的 kind 会在 dispatch 时明确报错，不静默跳过
HANDLERS: dict[str, Callable[[Session, Job], str]] = {
    JobKind.review.value: _run_review,
    JobKind.achievement_script.value: _run_achievement_script,
    JobKind.paper_batch.value: _run_paper_batch,
    JobKind.brief.value: _run_brief,
    JobKind.idea.value: _run_idea,
    JobKind.agent_chain.value: _run_agent_chain,
    JobKind.matrix.value: _run_matrix,
    JobKind.defense.value: _run_defense,
}


# ---------------------------------------------------------------------------
# 执行入口
# ---------------------------------------------------------------------------


def _discard_partial_result(
    db: Session, job: Job, *, also_completed: bool = False
) -> None:
    """取消 / 失败时清掉本次任务的产物。

    综述这条链路会在很早期就建出 Review 行（status=generating），
    取消后若留着，用户在列表里看到一条永远不动的「生成中」，
    既不能点开也没法删（删除接口在，但他不知道要删）。
    只删**本次任务自己建的**那条，靠 result_ref 定位。

    讲解稿（B5-25）走另一条路：**干完活才建行**，所以「生成中」的半成品不存在；
    只有「稿子刚写完、job 还没收尾」那几毫秒里点取消才会命中这里。
    命中时同样按 result_ref 删掉 —— 用户点了取消却多出一版稿子，
    与「已取消」的语义自相矛盾。

    `also_completed=True` 用在**取消**分支：活儿可能刚好在用户点取消之后
    几毫秒内干完了（最后一个检查点已过）。此时那条综述是 completed，
    但用户看到「已取消」却又多出一条综述，语义自相矛盾 —— 一并删掉，
    连同审计里的记录一起留个坑比留一条幽灵结果更糟。

    失败分支**不删**已完成的结果：那说明活干完了、后面某步（如审计落账）
    才出错，结果本身是好的，删了是白扔。
    """
    if not job.result_ref:
        return
    try:
        result_id = uuid.UUID(job.result_ref)
    except ValueError:
        logger.warning("任务 %s 的 result_ref 不是合法 UUID：%s", job.id, job.result_ref)
        return

    if job.kind == JobKind.review.value:
        from app.models.review import Review, ReviewStatus

        review = db.get(Review, result_id)
        if review is None:
            return
        if review.status == ReviewStatus.generating.value or also_completed:
            db.delete(review)
            db.commit()
        return

    if job.kind == JobKind.achievement_script.value:
        from app.models.achievement_script import AchievementScript

        row = db.get(AchievementScript, result_id)
        if row is None:
            return
        # 讲解稿没有「部分完成」状态：行存在即稿子完整，所以只在取消时必须删。
        # 失败分支不删 —— 失败发生在落库之后（如收尾提交出错）时，稿子是好的。
        if also_completed:
            db.delete(row)
            db.commit()
        return

    if job.kind == JobKind.paper_batch.value:
        # **故意什么都不做**（B2-7，2026-12-04）。
        #
        # 论文批量的产物是「已覆盖的章节正文」，不是一条可删的行：
        # - 取消时已完成的那几章是**有效内容**，删掉等于把用户论文挖空；
        # - 想「还原成生成前」需要快照，而快照在前端（`useSnapshot`），
        #   后端拿不到生成前的原文 —— 硬删只会留下空白章，比少生成几章更糟。
        #
        # 所以这条链路没有半成品要清，只需把 job 标成 cancelled。
        return

    if job.kind == JobKind.brief.value:
        # 简报：先建 Brief 行再逐条挂条目，取消时留着就是一条「0 条的草稿」。
        # 与综述同一口径 —— 用户没拿到结果，就不该在列表里多出一条空简报。
        from app.models.brief import Brief, BriefItem

        brief = db.get(Brief, result_id)
        if brief is None:
            return
        # 条目由 FK 级联删（SQLite 需开 foreign_keys，本项目已开）；
        # 显式删一次更稳，也不依赖数据库配置。
        from sqlalchemy import delete as sa_delete

        db.execute(sa_delete(BriefItem).where(BriefItem.brief_id == brief.id))
        db.delete(brief)
        db.commit()
        return

    if job.kind == JobKind.agent_chain.value:
        # **故意不删**（B2-7）。AgentRun 是过程记录，取消时专门补了一条
        # 「跑到一半」的 run（见 `_save_cancelled_run`）——
        # 删掉它就等于把「我那次跑到第几步」一起抹了，而过程可见正是
        # 多智能体的唯一价值（B6-9）。
        return

    if job.kind == JobKind.idea.value:
        # **只在取消时删**（also_completed=True）。
        #
        # 失败分支不删，与其它 kind 相反 —— 因为 `ideas._fail` 有意把那行
        # 标成 archived 并写上 error，用户在列表里能看到「上次为什么没生成
        # 出来」。删掉等于把这条排查线索一起扔了。
        if not also_completed:
            return
        from app.models.idea import Idea

        idea = db.get(Idea, result_id)
        if idea is None:
            return
        db.delete(idea)
        db.commit()
        return


def _mark_cancelled(db: Session, job: Job) -> None:
    """把任务收尾成 cancelled，**幂等**。

    `check_cancelled()` 在检查点发现标记时**自己就会** transition 成 cancelled ——
    这是刻意的：任务在检查点最清楚「当前没有半成品要写」。所以走到这里时
    状态可能已经是 cancelled 了，再转一次会撞 `IllegalTransition`。
    """
    if job.status != JobStatus.cancelled.value:
        jobs_service.transition(db, job, JobStatus.cancelled.value)
    else:
        # 已经是 cancelled（检查点转的）。这里**必须 commit** ——
        # 调用方在 transition 之前把 result_ref 置了 None 并删了半成品，
        # 不提交的话 result_ref 会留着一个指向已删行的悬空 id。
        db.commit()


def run_job(job_id: uuid.UUID, *, session: Session | None = None) -> None:
    """执行任务。

    `session` 为 None 时**自己开会话** —— 这是 BackgroundTasks 的用法：
    请求级会话在响应返回时就关了，后台任务必须用自己的。

    `session` 不为 None 时复用它 —— 这是同步模式的用法。两件事必须一起发生：
    同一个事务里既建 job 又要立刻读结果，换会话就读不到未提交的数据。

    **测试注意**：测试库是内存 SQLite 且靠依赖覆盖注入，`SessionLocal()` 会连到
    另一条连接（= 另一个空库）。所以异步路径的测试要 monkeypatch 本模块的
    `SessionLocal`（见 `tests/test_jobs_api.py`）。

    所有异常都在这里收口：BackgroundTasks 里的异常不会变成 HTTP 响应，
    不吞掉的话它只会进日志，而用户那边看到一个永远 running 的任务。
    """
    own_session = session is None
    db = session if session is not None else SessionLocal()
    try:
        job = db.get(Job, job_id)
        if job is None:
            logger.warning("任务 %s 不存在，跳过执行", job_id)
            return
        if job.status != JobStatus.queued.value:
            # 已被取消（queued 时点取消会直接转 cancelled），不要再跑
            logger.info("任务 %s 当前状态 %s，不执行", job_id, job.status)
            return

        handler = HANDLERS.get(job.kind)
        if handler is None:
            jobs_service.transition(
                db,
                job,
                JobStatus.failed.value,
                error=f"暂不支持的 任务类型：{job.kind}",
                error_code="KIND_NOT_SUPPORTED",
            )
            return

        jobs_service.transition(db, job, JobStatus.running.value)
        try:
            result_ref = handler(db, job)
        except JobCancelled:
            _discard_partial_result(db, job, also_completed=True)
            job.result_ref = None
            _mark_cancelled(db, job)
            return
        except ApiError as exc:
            _discard_partial_result(db, job)
            jobs_service.transition(
                db,
                job,
                JobStatus.failed.value,
                error=exc.message,
                error_code=exc.code,
            )
            return
        except Exception as exc:  # noqa: BLE001 - 任务层必须收口
            logger.exception("任务 %s 执行失败", job_id)
            _discard_partial_result(db, job)
            jobs_service.transition(
                db,
                job,
                JobStatus.failed.value,
                error=f"{type(exc).__name__}: {exc}",
                error_code="INTERNAL",
            )
            return

        # handler 在收尾阶段可能已经被取消（最后一个检查点之后才点取消）
        if job.cancel_requested:
            _discard_partial_result(db, job, also_completed=True)
            job.result_ref = None
            _mark_cancelled(db, job)
            return

        jobs_service.transition(
            db, job, JobStatus.succeeded.value, result_ref=result_ref
        )
    finally:
        if own_session:
            db.close()


def reap_orphans() -> int:
    """把上次进程异常退出留下的 running 任务标为 failed。返回处理条数。

    为什么必须有：`BackgroundTasks` 与进程同生共死，重启 = 任务消失，
    但数据库里 status 还是 running。前端会一直轮询一个永不结束的任务。
    在应用启动时跑一次，用户看到的才是「服务重启中断，请重试」。

    只处理 running 与 queued：queued 同样不可能自己跑起来（没人在队列里了）。
    """
    db = SessionLocal()
    try:
        from sqlalchemy import select

        stale = list(
            db.scalars(
                select(Job).where(
                    Job.status.in_(
                        [JobStatus.queued.value, JobStatus.running.value]
                    )
                )
            ).all()
        )
        for job in stale:
            # **先清半成品再改状态**（2026-12-04 补）：进程崩溃时那条
            # status=generating 的综述会永久留着，用户在列表里看到一条
            # 永远「生成中」、点不开也删不掉的记录 —— 这正是本项要消灭的症状。
            # 第一版只改 job 状态没清数据，实测留下了 1 条孤儿。
            _discard_partial_result(db, job, also_completed=False)
            job.result_ref = None

            # 直接改字段而不是走 transition：queued→failed 与 running→failed 都在
            # 允许集里，但 transition 会拒绝「已经不在 allowed 里的」边缘情况，
            # 而这里是启动扫尾，必须清零，不能因为状态机而漏。
            job.status = JobStatus.failed.value
            job.error = "服务重启，任务已中断。请重新发起。"
            job.error_code = "SERVICE_RESTARTED"
            job.stage = None
            job.finished_at = job.finished_at or utcnow()
        if stale:
            db.commit()
            logger.warning("启动扫尾：%s 个中断任务已标为失败", len(stale))
        return len(stale)
    finally:
        db.close()
