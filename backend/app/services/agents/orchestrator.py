"""主控编排器（Sprint 10）：路由 → 执行（支持多 Agent 链式协作）→ 落库 → 汇总答复。

设计要点：
- 每一步都记录到 `steps`（agent、状态、耗时、结果摘要、错误），失败即中断且如实落 error；
- 链式协作时把前序结果作为 `context` 传给后续 Agent，实现真实协作而非各自为政；
- 汇总答复优先用大模型，未配置时用结构化摘要并**明确标注**，不伪装成模型输出。
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.agent import AgentRun, AgentRunStatus
from app.models.audit import AuditAction, AuditResult
from app.models.user import User
from app.services.agents import registry
from app.services.agents.registry import AgentSpec
from app.services.audit import record_audit

SUMMARY_SYSTEM = """你是科研辅助系统的主控 Agent。请把各专职 Agent 的执行结果，
用简洁的**中文**汇总给用户：先给结论，再给关键数据，最后提示下一步可做什么。
要求：只依据给定结果陈述，**不得编造**未提供的数据；若某 Agent 失败或被跳过，必须明确指出。
输出 JSON：{{"answer": "<markdown 文本>"}}。
"""


class AgentRunNotFound(LookupError):
    """运行记录不存在或不可见（越权一律视为不存在，不泄露存在性）。"""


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
) -> AgentRun:
    """执行一次多智能体任务并落库。

    - `chain` 非空时按顺序执行多个 Agent（前序结果作为后续 context），实现链式协作；
    - 否则用 `agent` 显式指定，或交由主控 Agent 路由。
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

    # 2) 逐个子 Agent 执行（失败即中断，保留已完成步骤）
    context: dict[str, Any] = {"task": task}
    for index, agent_key in enumerate(plan):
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
        try:
            result = registry.execute(spec, db, actor=actor, task=task, params=params, context=context)
        except Exception as exc:  # noqa: BLE001 - 统一落账，避免进程内异常吞掉证据
            step_error = str(exc) or exc.__class__.__name__
            steps.append(
                {
                    "index": index,
                    "agent": agent_key,
                    "status": "failed",
                    "duration_ms": int((time.perf_counter() - step_started) * 1000),
                    "error": step_error,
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


def list_runs(db: Session, *, actor: User, limit: int = 30) -> list[AgentRun]:
    """当前用户的运行历史（管理员可看全部）。"""
    conditions = [] if actor.role == "admin" else [AgentRun.user_id == actor.id]
    return list(
        db.scalars(
            select(AgentRun)
            .where(*conditions)
            .order_by(AgentRun.created_at.desc())
            .limit(min(limit, 100))
        ).all()
    )


def get_run(db: Session, *, actor: User, run_id: uuid.UUID) -> AgentRun:
    """按 id 取运行详情（越权访问一律 404，不泄露存在性）。"""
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
