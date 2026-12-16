"""全局研究助理（P8，2026-12-16）——**一句话 → 路由到已有 Agent → 它做了什么 + 产出链接**。

## 它是什么

用户在一个输入框里说一句话，主控路由（`registry.route_task`）判给某个专职 Agent；
如果那个 Agent 在**第一版支持的三条**里，就真的跑它（`orchestrator.run_task`），
把结果整理成「一张卡」：它做了什么 + 一个能点过去的产出链接。

| 支持的路由 | 跑什么 | 产出链接 |
|---|---|---|
| `search`（检索 Agent） | 库内片段检索 | `/library?ids=<命中的文献>`（文献库筛出这几篇） |
| `qa`（文档问答 Agent） | 一次 RAG 问答 | `/qa`（去问答页继续问；答案本身就在卡里） |
| `review`（综述 Agent） | 生成一份综述 | `/reviews?review=<id>`（打开综述详情） |

**其余 10 个 Agent 不跑**：返回 `kind=unsupported` 的卡 + 指路 `/agents`（多智能体协作页里
能显式指定任何一个 Agent 跑）。这是「**不做全自动**」的落点 —— 助理只做「一句话能直达的三件事」，
别的让用户自己确认后再跑（那 10 个里多数要花很长时间、或要参数）。

## 路由日志

每次提问都写一条 `assistant_routes`（含没执行的）：用户问了什么、判给谁、为什么、支不支持。
真跑了才有 `run_id`。`GET /assistant/routes` 把最近 N 条还给前端（「最近路由」区）。

## 为什么失败也返回 200

「执行失败」是**结果的一种**（没配大模型、检索为空…）。要给人看的是一张能解释的卡
（`kind=failed` + `error`），不是 HTTP 500 —— 前端不必为「路由成功但执行失败」单写一条错误分支。
真正会 4xx 的只有参数（task 太短 / 太长）。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.assistant import AssistantRoute
from app.models.user import User
from app.services.agents import orchestrator, registry

#: 第一版的 3 条路由（顺序 = 展示顺序）
SUPPORTED: tuple[str, ...] = ("search", "qa", "review")

#: 不支持时的兜底文案（前端直接显示）
UNSUPPORTED_FALLBACK = (
    "第一版助理只接 3 条路由：检索（→ 文献库列表）、问答（→ 答案）、综述（→ 综述详情）。"
    "这句话更像「{name}」的活 —— 去「多智能体协作」页指定它跑，那里能看完整轨迹。"
)

#: 每条支持的 Agent 跑完给什么「产出链接」
LINK_AGENTS = "/agents"
LINK_QA = "/qa"
LINK_LIBRARY = "/library"
LINK_REVIEWS = "/reviews"


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# 产出（「它做了什么 + 产出链接」）
# ---------------------------------------------------------------------------


def _link(label: str, to: str) -> dict[str, str]:
    return {"label": label, "to": to}


def _search_outcome(payload: dict[str, Any]) -> dict[str, Any]:
    """检索 Agent 的结果 → 卡：命中列表 + 去文献库看这几篇。"""
    hits = payload.get("hits") or []
    count = len(hits)
    if count == 0:
        return {
            "kind": "search",
            "headline": "没有检索到命中",
            "text": "库内检索没有命中这段描述 —— 换几个词，或去「文献检索」页放宽条件。",
            "total": 0,
            "items": [],
            "link": None,
        }

    items = [
        {
            "title": str(hit.get("title") or ""),
            "subtitle": f"{hit.get('year') or '年份未知'} · 相关度 {hit.get('score', 0)}",
            "snippet": str(hit.get("snippet") or "")[:180],
        }
        for hit in hits[:8]
    ]
    ids: list[str] = []
    for hit in hits:
        doc_id = str(hit.get("document_id") or "")
        if doc_id and doc_id not in ids:
            ids.append(doc_id)
    link = _link(f"在文献库看这 {len(ids)} 篇", f"{LINK_LIBRARY}?ids={','.join(ids[:20])}")
    return {
        "kind": "search",
        "headline": f"检索到 {count} 条命中",
        "text": str(payload.get("query") or ""),
        "total": count,
        "items": items,
        "link": link,
    }


def _qa_outcome(payload: dict[str, Any]) -> dict[str, Any]:
    """问答 Agent 的结果 → 卡：答案 + 引用；链接去问答页继续问。"""
    insufficient = bool(payload.get("insufficient"))
    answer = str(payload.get("answer") or "")
    citations = payload.get("citations") or []
    items = [
        {
            "title": str(item.get("document_title") or item.get("url") or "来源"),
            "subtitle": ("网络来源" if item.get("origin") == "web" else "库内文献")
            + (f" · {item['year']}" if item.get("year") else ""),
            "snippet": str(item.get("snippet") or "")[:180],
        }
        for item in citations
    ]
    headline = "资料不足，没能回答" if insufficient else "回答了这个问题"
    text = answer or str(payload.get("insufficient_reason") or "没有拿到答案")
    return {
        "kind": "qa",
        "headline": headline,
        "text": text,
        "total": len(citations),
        "items": items,
        "link": _link("去问答页继续问", LINK_QA),
    }


def _review_outcome(payload: dict[str, Any]) -> dict[str, Any]:
    """综述 Agent 的结果 → 卡：标题 + 篇数 + 可溯源率；链接打开综述详情。"""
    review_id = str(payload.get("review_id") or "")
    title = str(payload.get("title") or "未命名综述")
    status = str(payload.get("status") or "")
    rate = payload.get("traceable_rate")
    subtitle = f"{payload.get('document_count', 0)} 篇文献"
    if rate is not None:
        subtitle += f" · 可溯源率 {round(float(rate) * 100)}%"
    text = f"《{title}》"
    if status == "failed":
        text = f"《{title}》生成失败：{payload.get('error') or '未知原因'}"
    return {
        "kind": "review",
        "headline": "生成了一份综述" if status != "failed" else "综述生成失败",
        "text": text,
        "total": 1,
        "items": [{"title": title, "subtitle": subtitle, "snippet": ""}],
        "link": _link("打开综述详情", f"{LINK_REVIEWS}?review={review_id}") if review_id else None,
    }


def _outcome_for(agent: str, run: Any) -> dict[str, Any]:
    """按 Agent 把 run 的结果翻成一张卡。失败的 run 走兜底。"""
    if run.status != "succeeded" or not run.result:
        error = run.error or "执行失败（没有更多信息）"
        return {
            "kind": "failed",
            "headline": "执行失败",
            "text": error,
            "total": 0,
            "items": [],
            "link": _link("去多智能体协作页重试", LINK_AGENTS),
        }
    payload = (run.result or {}).get(agent) or {}
    if agent == "search":
        return _search_outcome(payload)
    if agent == "qa":
        return _qa_outcome(payload)
    if agent == "review":
        return _review_outcome(payload)
    # 不该走到这（SUPPORTED 只有三个）—— 如实说，不假装
    return {
        "kind": "failed",
        "headline": "这条路由的产出还没有整理成卡",
        "text": f"「{agent}」的结果无法展示；去「多智能体协作」页看完整结果。",
        "total": 0,
        "items": [],
        "link": _link("去多智能体协作页", LINK_AGENTS),
    }


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def _item(row: AssistantRoute) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "task": row.task,
        "agent": row.agent,
        "agent_name": row.agent_name,
        "reason": row.reason,
        "model": row.model,
        "supported": bool(row.supported),
        "run_id": str(row.run_id) if row.run_id else None,
        "created_at": row.created_at,
    }


def ask(db: Session, *, user: User, task: str) -> dict[str, Any]:
    """路由 → （支持时）执行 → 产出卡；并写一条路由日志。"""
    key, reason, model = registry.route_task(task, actor=user)
    spec = registry.AGENT_MAP[key]
    supported = key in SUPPORTED

    log = AssistantRoute(
        user_id=user.id,
        task=task[:2000],
        agent=key,
        agent_name=spec.name,
        reason=reason,
        model=model,
        supported=supported,
    )
    db.add(log)
    db.flush()

    run = None
    if supported:
        # `agent=` 显式传给 orchestrator：路由已经判过了，不再让它判第二次（省一次模型调用）。
        # run 自己的 route_reason 会是「用户显式指定 Agent」—— 真正的「为什么」在日志表里。
        run = orchestrator.run_task(db, actor=user, task=task, agent=key)
        log.run_id = run.id
        outcome = _outcome_for(key, run)
    else:
        outcome = {
            "kind": "unsupported",
            "headline": f"这件事该找「{spec.name}」",
            "text": UNSUPPORTED_FALLBACK.format(name=spec.name),
            "total": 0,
            "items": [],
            "link": _link("去多智能体协作", LINK_AGENTS),
        }

    db.commit()
    db.refresh(log)

    return {
        "task": task,
        "agent": key,
        "agent_name": spec.name,
        "reason": reason,
        "route_model": model,
        "supported": supported,
        "executed": run is not None,
        "run_id": str(run.id) if run is not None else None,
        "run_status": run.status if run is not None else None,
        "run_error": run.error if run is not None else None,
        "run_answer": run.answer if run is not None else None,
        "outcome": outcome,
        "log_id": str(log.id),
        "created_at": log.created_at,
    }


def list_routes(db: Session, *, user: User, limit: int = 20) -> list[dict[str, Any]]:
    """我的路由日志（最近 N 条，按时间倒序）。只返回自己的。"""
    rows = db.scalars(
        select(AssistantRoute)
        .where(AssistantRoute.user_id == user.id)
        .order_by(AssistantRoute.created_at.desc())
        .limit(max(1, min(limit, 100)))
    ).all()
    return [_item(row) for row in rows]


def log_by_id(db: Session, log_id: uuid.UUID) -> AssistantRoute | None:  # pragma: no cover
    """按 id 取日志（测试/排查用）。"""
    return db.get(AssistantRoute, log_id)
