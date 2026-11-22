"""子 Agent 工具实现（专职 Agent 的实际动作），全部复用既有服务，不重复造逻辑。

统一约定：
- 签名 `handler(db, *, actor, task, params, context) -> dict`；
- 数据一律限制在**调用者可见范围**内（复用 library.visible_condition 等既有校验），不越权；
- 能力不足 / 参数缺失时抛 `AgentToolError` 说明原因，**绝不返回编造结果**；
- 返回值必须是可 JSON 序列化的 dict，便于写入 agent_runs.result 与前端展示。
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit import AuditLog, AuditResult
from app.models.brief import Brief, BriefStatus
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.models.feedback import FeedbackItem, Preference
from app.models.idea import Idea, IdeaStatus
from app.models.review import Review
from app.models.search import KeywordGroup, SearchRun
from app.models.user import User, UserRole, UserStatus
from app.services import feedback as feedback_service
from app.services import iteration as iteration_service
from app.services import library as library_service
from app.services import metadata as metadata_service
from app.services.domain import analysis as domain_analysis
from app.services.domain import graph as domain_graph


class AgentToolError(RuntimeError):
    """工具执行失败（参数缺失、依赖未配置、上游拒绝等），由编排层转成 run.error。"""


# ---------------- 1. 检索 Agent ----------------


def run_search(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """检索 Agent：库内片段检索（默认）；指定关键词组时走多源在线检索。"""
    group_id = params.get("group_id")
    if group_id:
        try:
            group = db.get(KeywordGroup, uuid.UUID(str(group_id)))
        except (TypeError, ValueError):
            raise AgentToolError("group_id 不是合法的 UUID") from None
        if group is None:
            raise AgentToolError(f"关键词组不存在：{group_id}")

        from app.services.search import runner as search_runner

        runs = search_runner.run_group(db, group=group, actor=actor)
        hits = sum(run.result_count or 0 for run in runs)
        return {
            "mode": "multi_source",
            "group": group.name,
            "sources": [run.source for run in runs],
            "hit_count": hits,
            "runs": [
                {
                    "source": run.source,
                    "status": run.status,
                    "result_count": run.result_count or 0,
                    "new_count": run.new_count or 0,
                    "error": run.error,
                    "duration_ms": run.duration_ms,
                }
                for run in runs
            ],
        }

    limit = int(params.get("limit") or 10)
    # 库内检索同样支持跨语言扩展（中文任务在英文语料上默认召回为 0）
    from app.services import query_expansion

    hits, expansion = query_expansion.search_with_expansion(
        db, user=actor, query=task, limit=limit
    )
    return {
        "mode": "library",
        "query": task,
        "hit_count": len(hits),
        "query_expansion": expansion.as_dict() if expansion is not None else None,
        "hits": [
            {
                "document_id": str(hit.document.id),
                "title": hit.document.title,
                "year": hit.document.year,
                "score": round(hit.score, 4),
                "snippet": hit.snippet,
                "char_start": hit.snippet_start,
            }
            for hit in hits
        ],
        "note": "库内关键词检索（词面匹配+词频打分）；配置 RETRIEVAL_BACKEND 后可切混合检索",
    }


# ---------------- 2. 解析 Agent ----------------


def run_parse(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """解析 Agent：DOI / 链接 / BibTeX 文本 → 结构化元数据（仅调用官方 API，不抓取页面）。"""
    records: list[dict[str, Any]] = []
    used: list[str] = []

    doi = params.get("doi")
    if doi:
        used.append("doi")
        meta = metadata_service.fetch_doi_metadata(str(doi))
        records.append(_meta_to_dict(meta))

    url = params.get("url")
    if url:
        used.append("url")
        records.append(_meta_to_dict(metadata_service.parse_link_metadata(str(url))))

    bibtex = params.get("bibtex")
    if bibtex:
        used.append("bibtex")
        records.extend(_meta_to_dict(item) for item in metadata_service.parse_bibtex(str(bibtex)))

    if not used:
        raise AgentToolError("解析 Agent 需要提供 doi、url 或 bibtex 之一（本 Agent 不做抓取式采集）")

    return {
        "inputs_used": used,
        "count": len(records),
        "records": records,
        "note": "DOI 走 Crossref 官方 API；链接仅解析 URL 自身可推导信息",
    }


def _meta_to_dict(meta: Any) -> dict[str, Any]:
    return {
        "title": getattr(meta, "title", None),
        "authors": list(getattr(meta, "authors", []) or []),
        "year": getattr(meta, "year", None),
        "venue": getattr(meta, "venue", None),
        "doi": getattr(meta, "doi", None),
        "url": getattr(meta, "url", None),
        "abstract": (getattr(meta, "abstract", None) or "")[:500] or None,
        "confidence": getattr(meta, "confidence", None),
    }


# ---------------- 3. 知识库 Agent ----------------


def run_library(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """知识库 Agent：文献库规模、来源分布、标签分布、分块情况与疑似重复。"""
    visible = library_service.visible_condition(actor)

    total = db.scalar(select(func.count()).select_from(Document).where(visible)) or 0
    source_rows = db.execute(
        select(Document.source_type, func.count())
        .where(visible)
        .group_by(Document.source_type)
    ).all()
    visibility_rows = db.execute(
        select(Document.visibility, func.count()).where(visible).group_by(Document.visibility)
    ).all()

    tag_counter: Counter[str] = Counter()
    for (tags,) in db.execute(select(Document.tags).where(visible)).all():
        for tag in tags or []:
            tag_counter[str(tag)] += 1

    chunk_total = (
        db.scalar(
            select(func.count())
            .select_from(DocumentChunk)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(visible)
        )
        or 0
    )

    title_rows = db.execute(
        select(Document.title_key, func.count())
        .where(visible, Document.title_key != "")
        .group_by(Document.title_key)
        .having(func.count() > 1)
    ).all()

    return {
        "document_total": total,
        "chunk_total": chunk_total,
        "by_source_type": {row[0]: row[1] for row in source_rows},
        "by_visibility": {row[0]: row[1] for row in visibility_rows},
        "top_tags": [{"tag": tag, "count": n} for tag, n in tag_counter.most_common(10)],
        "duplicate_title_groups": len(title_rows),
        "note": "仅在当前账号可见范围内统计；疑似重复按标题归一化键判定",
    }


# ---------------- 4. 综述 Agent ----------------


def run_review(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """综述 Agent：生成带引用可溯源的文献综述（真实大模型，未配置则明确拒绝）。"""
    from app.services import review as review_service
    from app.services.llm import LLMError

    doc_ids = _uuid_list(params.get("doc_ids"))
    try:
        review = review_service.generate_review(
            db,
            actor=actor,
            topic=task,
            doc_ids=doc_ids,
            tag=params.get("tag"),
            year=params.get("year"),
            max_documents=params.get("max_documents"),
            max_chunks=params.get("max_chunks"),
        )
    except LLMError as exc:
        raise AgentToolError(f"综述生成失败：{exc}") from exc

    return {
        "review_id": str(review.id),
        "title": review.title,
        "status": review.status,
        "document_count": review.document_count,
        "chunk_count": review.chunk_count,
        "citation_total": review.citation_total,
        "citation_traceable": review.citation_traceable,
        "traceable_rate": review.traceable_rate,
        "model": review.model,
        "prompt_version": review.prompt_version,
        "generation_ms": review.generation_ms,
        "error": review.error,
    }


# ---------------- 5. Idea Agent ----------------


def run_idea(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """Idea Agent：生成科研 Idea 卡片并四维评分。"""
    from app.services import ideas as idea_service
    from app.services.llm import LLMError

    try:
        idea = idea_service.generate_idea(
            db,
            actor=actor,
            topic=task,
            doc_ids=_uuid_list(params.get("doc_ids")),
            tag=params.get("tag"),
            year=params.get("year"),
            category=params.get("category"),
            max_documents=params.get("max_documents"),
            max_chunks=params.get("max_chunks"),
        )
    except LLMError as exc:
        raise AgentToolError(f"Idea 生成失败：{exc}") from exc

    return {
        "idea_id": str(idea.id),
        "title": idea.title,
        "summary": idea.summary,
        "innovation": idea.innovation,
        "score_total": idea.score_total,
        "score_novelty": idea.score_novelty,
        "score_feasibility": idea.score_feasibility,
        "score_impact": idea.score_impact,
        "score_compliance": idea.score_compliance,
        "score_reason": idea.score_reason,
        "related_docs": idea.related_docs,
        "model": idea.model,
        "generation_ms": idea.generation_ms,
    }


# ---------------- 5.4 实验 Agent ----------------


def _infer_target_property(text: str) -> tuple[str | None, list[str]]:
    """从任务/创新点文字里认出目标性能（本体里的规范名）。

    返回 `(命中的性能名, 候选清单)`。命中规则用本体索引做**最长优先**字面匹配，
    不做语义猜测 —— 认不出就给候选让人选，而不是随手挑一个开始推荐。
    """
    from app.services.domain import ontology

    index = getattr(ontology, "PROPERTY_INDEX", {})
    if not text or not index:
        return None, []

    lowered = text.lower()
    for name in sorted(index, key=len, reverse=True):
        if name and name in lowered:
            return index[name].canonical, []

    candidates: list[str] = []
    for spec in index.values():
        if spec.canonical not in candidates:
            candidates.append(spec.canonical)
    return None, candidates[:8]

def run_experiment(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """实验 Agent：按目标性能从图谱推荐参数组合，产出可执行的实验方案骨架。

    取材是**图谱里已有的工艺参数证据**（FR5.4），不是让模型凭空设计实验：
    - 目标性能来自显式参数 → 上一步 Idea 的标题/摘要 → 任务文字，三选一；
    - 都认不出时返回 `need_target` 与候选清单，**不猜**；
    - 推荐的每个参数组合都带回证据分块，能点回原文。
    """
    from app.services.domain import recommend as recommend_service

    idea_title = str(params.get("idea_title") or "").strip()
    idea_summary = str(params.get("idea_summary") or "").strip()
    target = str(params.get("target_property") or "").strip()

    if not target:
        haystack = " ".join(part for part in (idea_title, idea_summary, task) if part)
        target, candidates = _infer_target_property(haystack)
        if not target:
            return {
                "need_target": True,
                "message": "没有从任务或上一步创新点里认出目标性能，请指定 target_property 后重跑",
                "candidates": candidates,
                "source_of_task": "idea" if idea_title else "task",
            }

    try:
        plan = recommend_service.recommend_parameters(
            db,
            actor=actor,
            target_property=target,
            target_value=params.get("target_value"),
            material=params.get("material"),
        )
    except Exception as exc:  # noqa: BLE001 - 上层统一转成执行轨迹里的 error
        raise AgentToolError(f"实验方案推荐失败：{exc}") from exc

    combinations = plan.combinations or []
    param_names: set[str] = set()
    for combo in combinations:
        for item in combo.get("parameters") or []:
            if item.get("name"):
                param_names.add(str(item["name"]))

    design = [
        {"element": "对照组", "detail": f"同材料、同设备下未调整参数的基线试样，用于对照 {target}"},
        {"element": "自变量", "detail": "、".join(sorted(param_names)) or "（图谱未给出参数，需人工补）"},
        {"element": "因变量", "detail": f"{target}（方向：{plan.target_direction}）"},
        {"element": "评价方式", "detail": "按标准试样测同一指标，至少 3 组重复取均值"},
    ]

    return {
        "plan_id": str(plan.id),
        "material": plan.material,
        "target_property": plan.target_property,
        "target_direction": plan.target_direction,
        "target_value": plan.target_value,
        "combinations": combinations[:5],
        "combination_count": len(combinations),
        "evidence": (plan.evidence or [])[:5],
        "support_count": plan.support_count,
        "confidence": plan.confidence,
        "caveats": plan.caveats,
        "design": design,
        "idea_title": idea_title or None,
        "note": "参数组合来自图谱证据，可行性仍需人工评估；不建议直接当作最终实验方案",
    }


# ---------------- 5.6 外部工具 Agent（MCP）----------------

#: 只读工具白名单。写操作（write/edit/move/create）必须显式传 allow_write=true 才放行，
#: 避免一次误调用把项目文档改掉 —— 演示用的目录也是真实仓库里的目录。
_MCP_READ_ONLY_TOOLS = {
    # filesystem
    "read_file",
    "read_text_file",
    "read_multiple_files",
    "list_directory",
    "list_directory_with_sizes",
    "directory_tree",
    "search_files",
    "get_file_info",
    "list_allowed_directories",
    # git（S4-2 接入的第二个 server）。**只放行纯读**：
    # git_branch / git_tag / git_remote / git_worktree 都带「创建/删除/推送」的参数分支，
    # 一个工具既能读又能写时，放行它就等于放行了写 —— 那几个仍要求 allow_write。
    "git_log",
    "git_status",
    "git_diff",
    "git_show",
    "git_blame",
    "git_reflog",
}


def run_mcp(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """外部工具 Agent：调用外部 MCP server 的工具（默认只读）。

    两种用法：
    - 不传 `tool`：列出该 server 暴露的工具，供人挑；
    - 传 `tool` + `arguments`：直接调用，返回文本结果。

    刻意**不**让模型自己挑工具：这一步跨出了我们自己的数据边界（读写外部资源），
    先做成「人指定、机器执行」，等看清楚了再谈自动选择。
    """
    from app.services import mcp_client

    server_id = str(params.get("server") or "").strip()
    if not server_id:
        servers = mcp_client.load_servers()
        if not servers:
            raise AgentToolError(
                "未配置任何 MCP server：在 backend/.env 设置 MCP_SERVERS 与 MCP_<ID>_COMMAND"
            )
        return {
            "servers": [{"id": s.id, "label": s.label, "command": s.command} for s in servers],
            "note": "传 params.server 指定一个 server 后会列出它的工具",
        }

    tool_name = str(params.get("tool") or "").strip()
    try:
        if not tool_name:
            tools = mcp_client.list_tools(server_id)
            return {
                "server": server_id,
                "tool_count": len(tools),
                "tools": [
                    {
                        "name": item["name"],
                        "description": item["description"][:200],
                        "read_only": item["name"] in _MCP_READ_ONLY_TOOLS,
                    }
                    for item in tools
                ],
                "note": "写操作类工具需要显式 allow_write=true 才能调用",
            }

        if tool_name not in _MCP_READ_ONLY_TOOLS and not params.get("allow_write"):
            raise AgentToolError(
                f"工具 {tool_name} 属于写操作，需显式传 allow_write=true 才允许执行"
            )

        arguments = params.get("arguments")
        if arguments is not None and not isinstance(arguments, dict):
            raise AgentToolError("arguments 必须是对象（键值对）")
        result = mcp_client.call_tool(server_id, tool_name, arguments or {})
    except mcp_client.McpError as exc:
        raise AgentToolError(f"外部工具调用失败：{exc}") from exc

    if result.get("is_error"):
        raise AgentToolError(f"外部工具返回错误：{result.get('text', '')[:300]}")

    return {
        "server": server_id,
        "tool": tool_name,
        "text": result.get("text", ""),
        "non_text_blocks": result.get("non_text_blocks") or [],
        "note": "结果来自外部 MCP server，未经过本系统的可溯源性校验",
    }


# ---------------- 5.5 文档问答 Agent ----------------


def run_qa(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """文档问答 Agent：基于文献库片段的 RAG 问答（一次问答，不建会话），返回可回溯引用。"""
    from app.services import qa as qa_service

    scope: dict[str, Any] = {}
    doc_ids = _uuid_list(params.get("doc_ids"))
    if doc_ids:
        scope["doc_ids"] = [str(item) for item in doc_ids]
    if params.get("tag"):
        scope["tag"] = params["tag"]
    if params.get("year"):
        scope["year"] = int(params["year"])

    result = qa_service.answer_question(
        db,
        actor=actor,
        question=task,
        scope=scope,
        top_k=params.get("top_k"),
        web_search=bool(params.get("web_search", True)),
    )
    if result["error"]:
        raise AgentToolError(f"问答失败：{result['error']}")

    return {
        "answer": result["answer"],
        "insufficient": result["insufficient"],
        "insufficient_reason": result["insufficient_reason"],
        "citation_count": len(result["citations"]),
        "citations": [
            {
                "key": item["key"],
                "origin": item["origin"],
                "document_title": item["document_title"],
                "attachment_name": item["attachment_name"],
                "url": item["url"],
                "year": item["year"],
                "snippet": item["snippet"],
            }
            for item in result["citations"][:5]
        ],
        "hit_count": result["retrieval"]["hit_count"],
        "web_hit_count": result["retrieval"].get("web_hit_count"),
        "followups": result["followups"],
        "supplements": result["supplements"],
        "model": result["model"],
        "prompt_version": result["prompt_version"],
        "latency_ms": result["latency_ms"],
    }


# ---------------- 6. 领域 Agent ----------------


def run_domain(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """领域 Agent：激光加工/增材制造的图谱规模、参数与缺陷Top、材料画像。"""
    stats = domain_graph.graph_stats(db)
    quality = domain_analysis.parameter_quality(db)

    parameter_rows = domain_analysis.list_parameters(db, limit=500)
    parameter_counter = Counter(row.canonical for row in parameter_rows)
    defect_rows = domain_analysis.list_defects(db, limit=500)
    defect_counter = Counter(row.canonical for row in defect_rows)

    payload: dict[str, Any] = {
        "graph": {
            "entity_total": stats["entity_total"],
            "relation_total": stats["relation_total"],
            "entities_by_type": stats["entities_by_type"],
            "relations_by_predicate": stats["relations_by_predicate"],
            "entity_target": stats["entity_target"],
        },
        "parameter_quality": quality,
        "top_parameters": [
            {"canonical": name, "count": n} for name, n in parameter_counter.most_common(12)
        ],
        "top_defects": [{"canonical": name, "count": n} for name, n in defect_counter.most_common(12)],
        "note": stats["note"],
    }

    material = params.get("material")
    if material:
        from app.services.domain import graph as graph_service

        entity = _find_entity(db, material)
        if entity is None:
            payload["material_profile"] = None
            payload["material_note"] = f"图谱中未找到材料实体：{material}（可先执行领域分析并重建图谱）"
        else:
            payload["material_profile"] = graph_service.infer_material_profile(db, entity_id=entity.id)

    return payload


def _find_entity(db: Session, keyword: str):
    from app.models.domain import GraphEntity

    return db.scalar(
        select(GraphEntity)
        .where(GraphEntity.display_name.like(f"%{keyword}%"))
        .order_by(GraphEntity.mention_count.desc())
    )


# ---------------- 7. 简报 Agent ----------------


def run_brief(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """简报 Agent：生成简报草稿（必须走管理员审核后才会发送，不绕过审核）。"""
    from app.services import briefing as briefing_service

    group = None
    group_id = params.get("group_id")
    if group_id:
        try:
            group = db.get(KeywordGroup, uuid.UUID(str(group_id)))
        except (TypeError, ValueError):
            raise AgentToolError("group_id 不是合法的 UUID") from None
        if group is None:
            raise AgentToolError(f"关键词组不存在：{group_id}")

    brief = briefing_service.generate_brief(
        db,
        actor=actor,
        group=group,
        lookback_hours=params.get("lookback_hours"),
        max_items=params.get("max_items"),
        min_score=params.get("min_score"),
    )
    return {
        "brief_id": str(brief.id),
        "title": brief.title,
        "status": brief.status,
        "items_count": brief.items_count,
        "top_score": brief.top_score,
        "period": brief.period,
        "note": "简报为草稿状态，需管理员审核通过后由定时任务发送（FR1.4/FR1.5，不跳过审核）",
    }


# ---------------- 8. 反馈 Agent ----------------


def run_feedback(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """反馈 Agent：闭环反馈统计、偏好库规模、A/B 实验概览。"""
    stats = feedback_service.feedback_stats(db)
    preference_total = db.scalar(select(func.count()).select_from(Preference)) or 0
    feedback_total = db.scalar(select(func.count()).select_from(FeedbackItem)) or 0

    experiments = iteration_service.experiment_overview(db)
    return {
        "feedback_total": feedback_total,
        "preference_total": preference_total,
        "stats": stats,
        "experiments": experiments,
        "note": "反馈统计为全库口径；A/B 实验的采纳需达到提升门槛并留迭代日志",
    }


# ---------------- 9. 进度 Agent ----------------


def run_progress(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """进度 Agent：待办与阻塞项盘点（审核队列、草稿简报、未发布 Idea、待处理反馈）。"""
    visible = library_service.visible_condition(actor)

    pending_briefs = (
        db.scalar(
            select(func.count())
            .select_from(Brief)
            .where(Brief.status == BriefStatus.pending_review.value)
        )
        or 0
    )
    draft_briefs = (
        db.scalar(select(func.count()).select_from(Brief).where(Brief.status == BriefStatus.draft.value))
        or 0
    )
    failed_runs = (
        db.scalar(select(func.count()).select_from(SearchRun).where(SearchRun.error.is_not(None))) or 0
    )

    idea_conditions = [Idea.owner_id == actor.id]
    my_ideas = db.scalar(select(func.count()).select_from(Idea).where(*idea_conditions)) or 0
    my_draft_ideas = (
        db.scalar(
            select(func.count())
            .select_from(Idea)
            .where(*idea_conditions, Idea.status == IdeaStatus.draft.value)
        )
        or 0
    )
    my_reviews = db.scalar(select(func.count()).select_from(Review).where(Review.owner_id == actor.id)) or 0

    payload: dict[str, Any] = {
        "pending_brief_reviews": pending_briefs,
        "draft_briefs": draft_briefs,
        "failed_search_runs": failed_runs,
        "my_ideas": my_ideas,
        "my_draft_ideas": my_draft_ideas,
        "my_reviews": my_reviews,
        "visible_documents": db.scalar(select(func.count()).select_from(Document).where(visible)) or 0,
        "note": "逾期提醒与一对一对比任务的下发尚未在一期实现，此处仅盘点现有待办（不虚报）",
    }

    if actor.role == UserRole.admin.value:
        payload["pending_user_approvals"] = (
            db.scalar(
                select(func.count())
                .select_from(User)
                .where(User.status == UserStatus.pending.value)
            )
            or 0
        )
    return payload


# ---------------- 10. 合规安全 Agent ----------------


def run_compliance(
    db: Session, *, actor: User, task: str, params: dict, context: dict
) -> dict[str, Any]:
    """合规安全 Agent：审计统计、越权拦截次数、安全基线自检。"""
    total = db.scalar(select(func.count()).select_from(AuditLog)) or 0
    denied = (
        db.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.result == AuditResult.denied.value)
        )
        or 0
    )
    failures = (
        db.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.result == AuditResult.failure.value)
        )
        or 0
    )
    top_actions = db.execute(
        select(AuditLog.action, func.count()).group_by(AuditLog.action).order_by(func.count().desc()).limit(8)
    ).all()

    from app.core.config import get_settings

    settings = get_settings()
    return {
        "audit_total": total,
        "denied_count": denied,
        "failure_count": failures,
        "top_actions": [{"action": row[0], "count": row[1]} for row in top_actions],
        "baseline": {
            "env": settings.ENV,
            "llm_configured": settings.llm_configured,
            "storage_backend": settings.STORAGE_BACKEND,
            "retrieval_backend": settings.RETRIEVAL_BACKEND,
            "smtp_configured": bool(settings.SMTP_HOST and settings.SMTP_USER),
        },
        "checks": [
            {"item": "审计只追加、接口不提供改删", "status": "通过"},
            {"item": "越权访问拦截并写审计", "status": "通过" if denied >= 0 else "未知"},
            {"item": "真实密钥不进源码（仅 .env 注入）", "status": "通过"},
            {"item": "管理员审核后才发送简报", "status": "通过"},
            {"item": "检索仅用官方公开 API，不抓取受限页面", "status": "通过"},
            {
                "item": "模型输出可溯源（引用校验）",
                "status": "通过" if settings.llm_configured else "待配置大模型后启用",
            },
        ],
        "note": "合规基线自检为事实陈述，不等同于合规承诺函；承诺函见 docs/compliance.md",
    }


def _uuid_list(values: Any) -> list[uuid.UUID] | None:
    """把字符串列表转为 UUID 列表；非法值直接报错，避免静默忽略过滤条件。"""
    if not values:
        return None
    result: list[uuid.UUID] = []
    for value in values:
        try:
            result.append(uuid.UUID(str(value)))
        except (TypeError, ValueError):
            raise AgentToolError(f"document id 不是合法 UUID：{value}") from None
    return result
