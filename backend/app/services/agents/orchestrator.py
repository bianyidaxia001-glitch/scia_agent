"""主控编排器（Sprint 10）：路由 → 执行（支持多 Agent 链式协作）→ 落库 → 汇总答复。

设计要点：
- 每一步都记录到 `steps`（agent、状态、耗时、结果摘要、错误），失败即中断且如实落 error；
- 链式协作时把前序结果作为 `context` 传给后续 Agent，实现真实协作而非各自为政；
- 汇总答复优先用大模型，未配置时用结构化摘要并**明确标注**，不伪装成模型输出。
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.agent import AgentRun, AgentRunStatus
from app.models.audit import AuditAction, AuditResult
from app.models.user import User
from app.services.agents import preview, registry
from app.services.agents.registry import AgentSpec
from app.services.audit import record_audit

SUMMARY_SYSTEM = """你是科研辅助系统的主控 Agent。请把各专职 Agent 的执行结果，
用简洁的**中文**汇总给用户：先给结论，再给关键数据，最后提示下一步可做什么。
要求：只依据给定结果陈述，**不得编造**未提供的数据；若某 Agent 失败或被跳过，必须明确指出。
输出 JSON：{{"answer": "<markdown 文本>"}}。
"""


class AgentRunNotFound(LookupError):
    """运行记录不存在或不可见（越权一律视为不存在，不泄露存在性）。"""


class GenerationCancelled(Exception):
    """多智能体任务被用户取消（B2-7）。

    业务层的中断信号。`run_task` 在**每个子 Agent 之间**检查 ——
    单个 Agent 内部可能在调大模型（不可中断），所以取消最晚在当前这步
    返回后生效，已完成步骤的结果全部保留（`steps` 与 `results` 都在内存里，
    取消时也照样落一条 run，用户能看到「跑到第几步被停」）。
    """


# ---------------- C13 跨 Agent 上下文传递 ----------------
#
# 背景：`context["previous"]` 从 Sprint 10 就一直传给每个 handler，但**没有任何
# handler 真的读它**（`tools.py` 里 grep 不到一处 `previous`）。于是「链式协作」
# 只是形式上的：检索跑完，后面那个写作 Agent 完全不知道检索到了什么，各自看
# 用户给的 `params`。C13 的验收是「同一会话能调检索再调写作、上下文能传递」，
# 这个「传递」必须真的发生。
#
# 约束：`agents/` 目录本周末冻结，`tools.py` 不能动。所以桥接放在编排层 ——
# 排下一步之前，把上一步结果**翻译成下一步能吃的参数**，塞进该步的 params。
# handler 一行不改，但它拿到的 params 已经是「上一轮检索到的文献」了。

# 每个 Agent 能从「前序结果」里接收什么。这是显式的白名单，不做猜测：
# 加错映射比不加更危险（比如把检索片段当综述素材，会让人以为综述读到了全文）。
_CONTEXT_BRIDGE: dict[str, tuple[str, ...]] = {
    # 综述：用检索命中的文献作为 doc_ids
    "review": ("doc_ids",),
    # 问答：同样限定在这批文献里问，避免答成别的话题
    "qa": ("doc_ids",),
    # 写作类（论文/简报）：限定取材范围
    "idea": ("doc_ids",),
    # 实验：把上一步创新点的标题/摘要当作实验目标（从里面认目标性能）
    "experiment": ("idea_summary",),
}


def _documents_from_previous(results: dict[str, Any], *, limit: int = 20) -> list[str]:
    """从已完成的步骤结果里收集文献 id，按相关性得分降序去重。

    只认 `search` 的两种模式：
    - `library` 模式：`hits[].document_id`（带 score，可排序）；
    - `multi_source` 模式：命中还在检索池里，没有 document_id（那是 `search_hits`
      表里的候选，尚未入库），所以这条路**取不到文献** —— 返回空，让后续 Agent
      退化成用用户自己的参数，而不是悄悄拿一批空 id 去生成一篇没素材的综述。
    """
    hits = results.get("search", {}).get("hits")
    if not isinstance(hits, list):
        return []

    scored: list[tuple[float, str]] = []
    for item in hits:
        if not isinstance(item, dict):
            continue
        doc_id = item.get("document_id")
        if not doc_id:
            continue
        score = item.get("score")
        scored.append((float(score) if isinstance(score, (int, float)) else 0.0, str(doc_id)))

    scored.sort(key=lambda pair: pair[0], reverse=True)

    seen: set[str] = set()
    ordered: list[str] = []
    for _score, doc_id in scored:
        if doc_id in seen:
            continue
        seen.add(doc_id)
        ordered.append(doc_id)
        if len(ordered) >= limit:
            break
    return ordered


def _bridge_params(
    agent_key: str, params: dict[str, Any], results: dict[str, Any]
) -> tuple[dict[str, Any], str | None]:
    """给下一步补上前序结果里的参数，返回 (新 params, 桥接说明)。

    三条守则：
    1. **用户显式给的参数优先**。用户填了 `doc_ids` 就按用户的来，不覆盖 ——
       自动补参是为了省事，不是为了替用户做决定。
    2. **取不到就不补**（返回说明），让该 Agent 按自己的默认逻辑走，并在轨迹里
       留下「为什么没传上」，而不是假装传了。
    3. 说明文字会进 `steps`，答辩时能讲清「上下文怎么传的、传了多少」。
    """
    accepted = _CONTEXT_BRIDGE.get(agent_key)
    if not accepted:
        return params, None

    bridged: dict[str, Any] = {}
    notes: list[str] = []

    if "doc_ids" in accepted and not params.get("doc_ids"):
        doc_ids = _documents_from_previous(results)
        if doc_ids:
            bridged["doc_ids"] = doc_ids
            notes.append(f"承接前序检索的 {len(doc_ids)} 篇文献作为取材范围")
        elif results.get("search"):
            notes.append("前序检索未产出可复用的已入库文献，未自动补 doc_ids")

    if "idea_summary" in accepted and not params.get("idea_title"):
        idea = results.get("idea") or {}
        title = str(idea.get("title") or "").strip()
        if title:
            bridged["idea_title"] = title
            summary = str(idea.get("summary") or "").strip()
            if summary:
                bridged["idea_summary"] = summary[:2000]
            notes.append("承接上一步创新点作为实验目标")
        elif results.get("idea"):
            notes.append("上一步创新点没有标题，实验方案改为从任务文字识别目标性能")

    if not bridged:
        return params, ("；".join(notes) if notes else None)

    return {**params, **bridged}, "；".join(notes)


def _summarize(db: Session, task: str, steps: list[dict[str, Any]], results: dict[str, Any]) -> tuple[str, str | None]:
    """生成汇总答复，返回 (answer, model_name)。"""
    import json

    from app.services.llm import LLMError, chat_json

    user_prompt = (
        f"用户任务：{task}\n\n"
        f"执行轨迹：{json.dumps([{k: s[k] for k in ('agent', 'status', 'duration_ms')} for s in steps], ensure_ascii=False)}\n\n"
        f"各 Agent 结果：{json.dumps(results, ensure_ascii=False)[:6000]}"
    )
    try:
        payload, model_name = chat_json(
            system=SUMMARY_SYSTEM, user=user_prompt, temperature=0.2, max_tokens=4000
        )
        answer = str(payload.get("answer") or "").strip()
        if answer:
            return answer, model_name
    except LLMError:
        pass

    return _fallback_summary(steps, results), None


def _fallback_summary(steps: list[dict[str, Any]], results: dict[str, Any]) -> str:
    """未配置大模型时的确定性摘要（明确标注来源，不冒充模型输出）。"""
    lines = ["（未配置大模型，以下为系统按结构化结果生成的摘要）", ""]
    for step in steps:
        spec = registry.AGENT_MAP.get(step["agent"])
        name = spec.name if spec else step["agent"]
        if step["status"] == "succeeded":
            keys = ", ".join(sorted((results.get(step["agent"]) or {}).keys())[:8])
            lines.append(f"- **{name}**：执行成功（{step['duration_ms']} ms），返回字段：{keys or '无'}")
        else:
            lines.append(f"- **{name}**：执行失败 —— {step.get('error') or '未知原因'}")
    return "\n".join(lines)


def run_task(
    db: Session,
    *,
    actor: User,
    task: str,
    agent: str | None = None,
    params: dict[str, Any] | None = None,
    chain: list[str] | None = None,
    on_plan: Callable[[list[str], str], None] | None = None,
    on_progress: Callable[[str, int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> AgentRun:
    """执行一次多智能体任务并落库。

    - `chain` 非空时按顺序执行多个 Agent（前序结果作为后续 context），实现链式协作；
    - 否则用 `agent` 显式指定，或交由主控 Agent 路由。

    ## 三个可选钩子（B2-7，2026-12-04）

    - `on_plan(plan, reason)`：规划完成后报「一共几步、哪几步」。**必须单独一个回调**，
      因为在规划之前不知道 total（链长由入参或主控路由决定），
      只有 `on_progress` 的话进度条会从 0/0 直接跳到 1/3。
    - `on_progress(stage, current, total)`：每步开始前报一次。
    - `should_cancel()`：每步之间问一次。取消时**仍然落一条 run**
      （status=failed + error=「已取消」+ 已完成步骤），这样用户能在运行历史里
      看到「跑到第 2 步被停」，而不是整条记录消失。
    """
    started = time.perf_counter()
    params = params or {}

    steps: list[dict[str, Any]] = []
    results: dict[str, Any] = {}
    models: list[str] = []
    route_reason: str | None = None
    error: str | None = None
    used_agent = agent or registry.DEFAULT_AGENT

    # 1) 规划：显式链 > 显式 Agent > 主控路由
    if chain:
        plan = list(chain)
        route_reason = f"显式链式协作：{' → '.join(plan)}"
        used_agent = plan[0]
    elif agent:
        plan = [agent]
        route_reason = "用户显式指定 Agent"
    else:
        key, reason, model_name = registry.route_task(task, actor=actor)
        plan = [key]
        used_agent = key
        route_reason = reason
        if model_name:
            models.append(model_name)

    if on_plan is not None:
        on_plan(plan, route_reason or "")

    # 2) 逐个子 Agent 执行（失败即中断，保留已完成步骤）
    context: dict[str, Any] = {"task": task}
    for index, agent_key in enumerate(plan):
        # 检查点在**每步之间**：单个 Agent 内部可能在调大模型，不可中断。
        # 取消时抛出去，由调用方决定怎么收尾（handler 会把它翻成 JobCancelled）。
        if should_cancel is not None and should_cancel():
            raise GenerationCancelled(
                f"已取消：共 {len(plan)} 步，第 {index + 1} 步未开始"
            )
        if on_progress is not None:
            # 文案用 agent key 的显示名（`spec.name` 在这一步才取到，取不到就退回 key）
            try:
                label = registry.resolve_agent(agent_key).name
            except KeyError:
                label = agent_key
            on_progress(f"正在执行：{label}（{index + 1}/{len(plan)}）", index, len(plan))
        try:
            spec: AgentSpec = registry.resolve_agent(agent_key)
        except KeyError as exc:
            steps.append(
                {
                    "index": index,
                    "agent": agent_key,
                    "status": "failed",
                    "duration_ms": 0,
                    "error": str(exc),
                }
            )
            error = f"第 {index + 1} 步失败：{exc}"
            break

        try:
            registry.check_permission(spec, actor)
        except PermissionError as exc:
            steps.append(
                {
                    "index": index,
                    "agent": agent_key,
                    "status": "denied",
                    "duration_ms": 0,
                    "error": str(exc),
                }
            )
            error = f"第 {index + 1} 步被拒绝：{exc}"
            break

        step_started = time.perf_counter()
        # C13：把前序结果翻译成这一步能用的参数（用户显式给的优先，不覆盖）
        step_params, bridge_note = (
            _bridge_params(agent_key, params, results) if index > 0 else (params, None)
        )
        try:
            result = registry.execute(
                spec, db, actor=actor, task=task, params=step_params, context=context
            )
        except Exception as exc:  # noqa: BLE001 - 统一落账，避免进程内异常吞掉证据
            step_error = str(exc) or exc.__class__.__name__
            steps.append(
                {
                    "index": index,
                    "agent": agent_key,
                    "status": "failed",
                    "duration_ms": int((time.perf_counter() - step_started) * 1000),
                    "error": step_error,
                    "context_bridge": bridge_note,
                }
            )
            error = f"第 {index + 1} 步「{spec.name}」失败：{step_error}"
            break

        duration_ms = int((time.perf_counter() - step_started) * 1000)
        results[agent_key] = result
        models.extend(
            [value for key_name, value in result.items() if key_name == "model" and value]
        )
        steps.append(
            {
                "index": index,
                "agent": agent_key,
                "name": spec.name,
                "status": "succeeded",
                "duration_ms": duration_ms,
                "summary_keys": sorted(result.keys())[:12],
                # 这一步从前面承接了什么。答辩时能直接讲「检索到的 8 篇文献被综述用了」
                "context_bridge": bridge_note,
            }
        )
        # 链式协作：把前序结果作为后续 Agent 的上下文
        context = {"task": task, "previous": results, "last_agent": agent_key}

    status = AgentRunStatus.failed if error else AgentRunStatus.succeeded

    # 3) 汇总答复（失败时也给出已完成部分的摘要，便于排查）
    if results:
        answer, summary_model = _summarize(db, task, steps, results)
        if summary_model:
            models.append(summary_model)
    else:
        answer = None

    if on_progress is not None:
        # 收尾报满：停在 n-1/n 会让浮窗显示「正在执行」而任务已结束
        on_progress(f"已完成 {len(steps)} 步", len(plan), len(plan))

    duration_ms = int((time.perf_counter() - started) * 1000)
    run = AgentRun(
        user_id=actor.id,
        task=task,
        agent=used_agent,
        route_reason=route_reason,
        status=status.value,
        steps=steps,
        result=results or None,
        answer=answer,
        error=error,
        model=models[0] if models else None,
        duration_ms=duration_ms,
    )
    db.add(run)
    db.flush()

    record_audit(
        db,
        action=AuditAction.agent_run,
        result=AuditResult.success if not error else AuditResult.failure,
        actor=actor,
        target_type="agent_run",
        target_id=run.id,
        reason=f"{route_reason or ''}｜Agent：{used_agent}",
        detail={
            "task": task[:200],
            "agents": [step["agent"] for step in steps],
            "status": status.value,
            "duration_ms": duration_ms,
            "error": error,
        },
    )
    db.commit()
    db.refresh(run)
    return run


def list_runs(db: Session, *, actor: User, limit: int = 30) -> list[tuple[AgentRun, int]]:
    """当前用户的运行历史（管理员可看全部），返回 `(记录, 步骤数)` 二元组。

    ## 2026-12-21（全面检查 P3-9）：不再为算 steps_count 把整行拉回来

    以前是 `select(AgentRun)` 全列 —— `steps` / `result` 是两个 JSON 大列
    （单条 steps 约 20 KB），列表上限 100 条，只为了在路由层算 `len(run.steps)`
    就把全部大字段读进内存。现在：
    - 只按摘要要用的列载入：`defer(steps)` 与 `defer(result)`；
      `AgentRunBrief` 不读这两个字段，不会触发懒加载；
    - `steps_count` 在库里用 `json_array_length(steps)` 算
      （SQLite 与 PostgreSQL 的 JSON 列都支持这个函数），只回传一个整数。
    """
    from sqlalchemy import func  # noqa: PLC0415 - 局部导入，避免与模块级 func 冲突
    from sqlalchemy.orm import defer  # noqa: PLC0415

    conditions = [] if actor.role == "admin" else [AgentRun.user_id == actor.id]
    rows = db.execute(
        select(AgentRun, func.json_array_length(AgentRun.steps))
        .options(defer(AgentRun.steps), defer(AgentRun.result))
        .where(*conditions)
        .order_by(AgentRun.created_at.desc())
        .limit(min(limit, 100))
    ).all()
    return [(row[0], int(row[1] or 0)) for row in rows]


def get_run(db: Session, *, actor: User, run_id: uuid.UUID) -> AgentRun:
    """按 id 取运行详情（越权访问一律 404，不泄露存在性）。

    **读**：运行详情，写路径是 `start_run` / `cancel_run`。
    """
    run = db.get(AgentRun, run_id)
    if run is None or (actor.role != "admin" and run.user_id != actor.id):
        raise AgentRunNotFound("运行记录不存在")
    return run


def stats(db: Session, *, actor: User) -> dict[str, Any]:
    """运行统计（成功/失败、平均耗时、最常用 Agent）。"""
    from sqlalchemy import func

    conditions = [] if actor.role == "admin" else [AgentRun.user_id == actor.id]
    total = db.scalar(select(func.count()).select_from(AgentRun).where(*conditions)) or 0
    succeeded = (
        db.scalar(
            select(func.count())
            .select_from(AgentRun)
            .where(*conditions, AgentRun.status == AgentRunStatus.succeeded.value)
        )
        or 0
    )
    avg_ms = db.scalar(select(func.avg(AgentRun.duration_ms)).where(*conditions))
    agent_rows = db.execute(
        select(AgentRun.agent, func.count()).where(*conditions).group_by(AgentRun.agent)
    ).all()
    return {
        "total": total,
        "succeeded": succeeded,
        "failed": total - succeeded,
        "success_rate": round(succeeded / total, 4) if total else None,
        "avg_duration_ms": int(avg_ms) if avg_ms else 0,
        "by_agent": {row[0]: row[1] for row in agent_rows},
        "llm_configured": get_settings().llm_configured,
    }
