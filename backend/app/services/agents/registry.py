"""Agent 注册表与主控路由（Sprint 10）。

- 每个子 Agent 有明确的 key、职责描述、规则关键词与处理器；
- 主控 Agent 先尝试用大模型做意图路由（输出 JSON），未配置模型或解析失败时
  **回退到关键词规则路由**，并在 route_reason 中如实标注所用方式（不伪装成模型决策）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models.user import User
from app.services.agents import tools


@dataclass(frozen=True)
class AgentSpec:
    """子 Agent 元信息。"""

    key: str
    name: str
    description: str
    keywords: tuple[str, ...]
    handler: Callable[..., dict[str, Any]]
    admin_only: bool = False


AGENTS: tuple[AgentSpec, ...] = (
    AgentSpec(
        key="search",
        name="检索 Agent",
        description="库内片段检索与多源在线检索，返回可引用命中",
        keywords=("检索", "搜索", "查找", "搜集", "查文献", "找文献", "search"),
        handler=tools.run_search,
    ),
    AgentSpec(
        key="parse",
        name="解析 Agent",
        description="DOI / 链接 / BibTeX 解析为结构化元数据",
        keywords=("解析", "元数据", "doi", "bibtex", "抽取信息", "识别文献信息"),
        handler=tools.run_parse,
    ),
    AgentSpec(
        key="library",
        name="知识库 Agent",
        description="文献库规模、来源与标签分布、分块与疑似重复统计",
        keywords=("文献库", "知识库", "库存", "多少文献", "统计", "去重", "分块"),
        handler=tools.run_library,
    ),
    AgentSpec(
        key="review",
        name="综述 Agent",
        description="生成带引用可溯源校验的文献综述",
        keywords=("综述", "文献综述", "梳理", "总结文献", "research review"),
        handler=tools.run_review,
    ),
    AgentSpec(
        key="idea",
        name="IDR Agent",
        description="生成科研 IDR 并四维评分",
        keywords=("idea", "想法", "创新点", "研究点", "选题", "创新方向"),
        handler=tools.run_idea,
    ),
    AgentSpec(
        key="experiment",
        name="实验 Agent",
        description="按目标性能从图谱推荐参数组合，产出带证据的实验方案骨架",
        keywords=("实验", "实验方案", "实验设计", "参数组合", "验证方案", "experiment"),
        handler=tools.run_experiment,
    ),
    AgentSpec(
        key="mcp",
        name="外部工具 Agent",
        description="调用外部 MCP server 的工具（默认只读）：本地文件、本仓库 Git 历史",
        # git 关键词是 S4-2 接第二个 server 时补的：不补的话「看看最近的提交」
        # 会被智能路由分给别的 Agent，而人得先知道要选「外部工具」才用得上。
        keywords=(
            "mcp",
            "外部工具",
            "文件",
            "目录",
            "读文件",
            "列目录",
            "filesystem",
            "git",
            "提交历史",
            "commit",
            "变更记录",
        ),
        handler=tools.run_mcp,
    ),
    AgentSpec(
        key="qa",
        name="文档问答 Agent",
        description="基于文献库片段的 RAG 问答，返回可回溯引用；资料不足时明确说明",
        keywords=(
            "问答",
            "提问",
            "问一下",
            "请问",
            "什么是",
            "是什么",
            "有哪些",
            "为什么",
            "如何",
            "怎么",
            "解释",
            "帮我查",
        ),
        handler=tools.run_qa,
    ),
    AgentSpec(
        key="domain",
        name="领域 Agent",
        description="激光加工/增材制造：工艺参数、缺陷本体、知识图谱与材料画像",
        keywords=(
            "工艺参数",
            "缺陷",
            "知识图谱",
            "图谱",
            "材料",
            "激光",
            "增材",
            "lpbf",
            "实验方案",
        ),
        handler=tools.run_domain,
    ),
    AgentSpec(
        key="brief",
        name="简报 Agent",
        description="基于检索命中生成简报草稿（须管理员审核后发送）",
        keywords=("简报", "日报", "周报", "推送", "汇总"),
        handler=tools.run_brief,
    ),
    AgentSpec(
        key="feedback",
        name="反馈 Agent",
        description="闭环反馈统计、偏好库与 A/B 实验概览",
        keywords=("反馈", "偏好", "评分", "评价", "a/b", "ab 实验", "迭代"),
        handler=tools.run_feedback,
    ),
    AgentSpec(
        key="progress",
        name="进度 Agent",
        description="盘点待办与阻塞项（审核队列、草稿简报、失败检索、我的产出）",
        keywords=("进度", "待办", "任务", "提醒", "未完成", "积压"),
        handler=tools.run_progress,
    ),
    AgentSpec(
        key="compliance",
        name="合规安全 Agent",
        description="审计统计、越权拦截与安全基线自检（仅管理员）",
        keywords=("合规", "安全", "审计", "权限", "风险", "越权"),
        handler=tools.run_compliance,
        admin_only=True,
    ),
)

AGENT_MAP: dict[str, AgentSpec] = {spec.key: spec for spec in AGENTS}

DEFAULT_AGENT = "library"

ROUTE_SYSTEM = """你是科研辅助系统的**主控 Agent**，负责把用户任务分派给最合适的专职 Agent。

可选 Agent（只能从中选一个，返回其 key）：
{agents}

要求：
1. 只返回 JSON：{{"agent": "<key>", "reason": "<一句话中文理由>"}}；
2. agent 必须是上面列出的 key 之一；
3. 若任务同时涉及多个，选择**最贴近用户显式诉求**的那一个。
"""


def agent_catalog() -> list[dict[str, Any]]:
    """对外暴露的 Agent 目录（前端展示与路由说明用）。"""
    return [
        {
            "key": spec.key,
            "name": spec.name,
            "description": spec.description,
            "keywords": list(spec.keywords),
            "admin_only": spec.admin_only,
        }
        for spec in AGENTS
    ]


def _candidates(actor: User | None) -> tuple[AgentSpec, ...]:
    """按调用者角色过滤候选 Agent（管理员专属 Agent 不对普通成员路由）。"""
    if actor is not None and actor.role != "admin":
        return tuple(spec for spec in AGENTS if not spec.admin_only)
    return AGENTS


def rule_route(task: str, *, actor: User | None = None) -> tuple[str, str]:
    """关键词规则路由：命中最多者胜出，全部未命中时用默认 Agent。"""
    text = (task or "").lower()
    candidates = _candidates(actor)
    scored: list[tuple[int, str]] = []
    for spec in candidates:
        score = sum(1 for keyword in spec.keywords if keyword.lower() in text)
        if score:
            scored.append((score, spec.key))

    if not scored:
        # 默认 Agent 若不在候选范围内（如被权限过滤掉），退到第一个可用 Agent
        default_spec = AGENT_MAP.get(DEFAULT_AGENT)
        if default_spec is not None and default_spec in candidates:
            return default_spec.key, f"规则路由：未命中专职关键词，回退到默认「{default_spec.name}」"
        fallback = candidates[0]
        return fallback.key, f"规则路由：未命中专职关键词，回退到「{fallback.name}」"

    scored.sort(key=lambda item: (-item[0], item[1]))
    score, key = scored[0]
    spec = AGENT_MAP[key]
    return key, f"规则路由：命中「{spec.name}」关键词 {score} 处"


def route_task(task: str, *, actor: User | None = None) -> tuple[str, str, str | None]:
    """路由任务，返回 (agent_key, route_reason, model_name)。

    优先用大模型判定；未配置模型、网络失败或输出非法时回退规则路由，理由中如实标注。
    管理员专属 Agent 不会路由给普通成员。
    """
    from app.services.llm import LLMError, chat_json

    candidates = _candidates(actor)
    catalog_text = "\n".join(f"- {spec.key}：{spec.name} —— {spec.description}" for spec in candidates)
    try:
        payload, model_name = chat_json(
            system=ROUTE_SYSTEM.format(agents=catalog_text),
            user=task,
            temperature=0.0,
            max_tokens=1500,
        )
    except LLMError as exc:
        key, reason = rule_route(task, actor=actor)
        return key, f"{reason}（大模型路由不可用：{exc.kind}）", None

    key = str(payload.get("agent") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    if key not in {spec.key for spec in candidates}:
        fallback_key, fallback_reason = rule_route(task, actor=actor)
        return fallback_key, f"模型返回不可用 agent「{key}」，{fallback_reason}", model_name

    return key, f"主控 Agent 路由：{reason or '由大模型判定'}", model_name


def resolve_agent(key: str) -> AgentSpec:
    """按 key 取 Agent；未知 key 明确报错，不静默兜底。"""
    spec = AGENT_MAP.get(key)
    if spec is None:
        raise KeyError(f"未知 Agent：{key}")
    return spec


def check_permission(spec: AgentSpec, actor: User) -> None:
    """Agent 级权限校验。"""
    if spec.admin_only and actor.role != "admin":
        raise PermissionError(f"「{spec.name}」仅管理员可调用")


def execute(
    spec: AgentSpec,
    db: Session,
    *,
    actor: User,
    task: str,
    params: dict[str, Any],
    context: dict[str, Any],
) -> dict[str, Any]:
    """调用子 Agent 的处理器。"""
    return spec.handler(db, actor=actor, task=task, params=params, context=context)
