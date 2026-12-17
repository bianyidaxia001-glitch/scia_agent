"""大模型 provider 与对比接口（B3/B4/B6）。

## 三个端点各管一件事

| 端点 | 用途 |
|---|---|
| `GET /llm/providers` | 列出可用模型，前端画下拉；**同时给出为什么不可用** |
| `POST /llm/compare` | 同一道题跑多个模型，返回逐条 token/耗时 |
| `GET /llm/health` | 逐个探活（真发一个小请求），用于「能不能用」的自检 |

## 谁能调（2026-12-17）

| 端点 | 谁 | 为什么 |
|---|---|---|
| `GET /llm/providers`、`POST /llm/compare` | 任意登录用户 | 「多智能体协作 → 我的助手」试运行时也走这两个（带自定义 system 的一次普通调用） |
| `GET /llm/prompts`、`/llm/prompts/{task}`、`/llm/prompts/reload`、`/llm/compare-prompts` | **仅管理员** | 提示词模板对比是开发工具，只在大模型对比页（仅管理员）里用 |

「大模型对比」页本身是**开发/管理员工具** —— 对比各模型性能、决定系统内置哪个模型。
学生看的「用哪个模型」在提问时已经由系统选好，不该由学生去挑（`/llm-compare` 路由 meta.roles 与
侧栏 `FOOTER_NAV` 都只给了 `admin`）。但 `/llm/compare` 本身不能锁：我的助手在用它。

## B6 的核心：不可用时必须说清怎么办

原话要求「模型不可用（无 Key / Ollama 未启动）时有明确提示与降级说明，不报 500」。

所以这里所有失败都转成结构化信息：
`error_kind` 区分 `not_configured` / `network` / `invalid_response`，
前端按 kind 给不同的修复建议，而不是统一弹「请求失败」。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user, require_admin
from app.models.user import User
from app.core.errors import ApiError
from app.schemas.llm import (
    CompareItem,
    ComparePromptsRequest,
    ComparePromptsResponse,
    CompareRequest,
    CompareResponse,
    PromptDetailResponse,
    PromptListResponse,
    PromptReloadResponse,
    PromptTaskInfo,
    PromptVariantResult,
    ProviderInfo,
    ProviderListResponse,
)
from app.services import llm_compare, llm_providers, prompt_store
from app.services.llm import LLMError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/llm", tags=["大模型"])

#: 未配置时的修复指引。写成常量而不是内联，避免三处提示文案不一致。
_NO_PROVIDER_HINT = (
    "在 backend/.env 里配置模型端点。单模型：LLM_BASE_URL + LLM_MODEL；"
    "多模型：LLM_PROVIDERS=id1,id2 再按 LLM_<ID>_BASE_URL/_MODEL/_API_KEY 各配三行"
)


def _provider_info(provider: llm_providers.Provider) -> ProviderInfo:
    return ProviderInfo(
        id=provider.id,
        label=provider.label,
        model=provider.model,
        is_local=provider.is_local,
        supports_vision=provider.supports_vision,
        # 不回传 base_url 与 key —— 前端不需要，回传只会扩大泄露面。
        # 但 base_url 的「是否本地」已经由 is_local 表达了。
        configured=provider.configured,
    )


@router.get("/providers", response_model=ProviderListResponse, summary="可用模型列表")
def list_providers(_user: User = Depends(get_current_user)) -> ProviderListResponse:
    """返回可切换的模型。

    **一个都没配时不报错**，而是返回空列表 + 一句可操作的话。
    报错会让前端的下拉框整个挂掉，用户连"该去配什么"都看不到。
    """
    providers = llm_providers.list_providers()
    items = [_provider_info(provider) for provider in providers]

    if not items:
        return ProviderListResponse(
            items=[],
            can_switch=False,
            has_vision=False,
            message=f"未配置大模型。{_NO_PROVIDER_HINT}",
            how_to_fix=_NO_PROVIDER_HINT,
        )

    has_vision = any(provider.supports_vision for provider in providers)
    if len(items) == 1:
        message = f"当前只有 1 个模型（{items[0].label}），无需切换"
    else:
        message = f"可切换 {len(items)} 个模型"

    return ProviderListResponse(
        items=items,
        can_switch=len(items) > 1,
        has_vision=has_vision,
        message=message,
        how_to_fix=None,
    )


@router.post("/compare", response_model=CompareResponse, summary="同一问题多模型对比")
def compare_models(
    payload: CompareRequest,
    _user: User = Depends(get_current_user),
) -> CompareResponse:
    """让选中的模型依次回答同一题，返回 token 与耗时。

    逐个失败不整体失败：一个模型挂了，其他模型的结果仍然要给出来 ——
    否则「对比」这个功能在混合环境（云端有 key、本地没启动）下完全不可用。
    """
    try:
        outcomes = llm_compare.compare(
            system=payload.system,
            user=payload.prompt,
            provider_ids=payload.provider_ids or None,
            temperature=payload.temperature,
        )
    except LLMError as exc:
        # 只在「一个 provider 都没有」时走到这里
        return CompareResponse(
            items=[],
            any_ok=False,
            message=str(exc),
            how_to_fix=_NO_PROVIDER_HINT,
        )

    items = [CompareItem(**outcome.as_dict()) for outcome in outcomes]
    any_ok = any(item.ok for item in items)

    if not items:
        message = f"没有可对比的模型。{_NO_PROVIDER_HINT}"
        how_to_fix = _NO_PROVIDER_HINT
    elif not any_ok:
        message = "所有模型都调用失败，见每行的错误说明"
        how_to_fix = "检查 API Key 是否有效、本地模型是否已启动（ollama list）"
    else:
        # 用最快那次做基准，说清「便宜多少」—— 这是这张表存在的理由
        fastest = min((item for item in items if item.ok), key=lambda i: i.latency_ms)
        message = f"{sum(1 for i in items if i.ok)}/{len(items)} 个模型成功，最快为 {fastest.label}（{fastest.latency_ms} ms）"
        how_to_fix = None

    return CompareResponse(
        items=items, any_ok=any_ok, message=message, how_to_fix=how_to_fix
    )


# ---------------------------------------------------------------- 提示词配置（S4-1）


@router.get("/prompts", response_model=PromptListResponse, summary="提示词模板清单")
def list_prompts(_admin: User = Depends(require_admin)) -> PromptListResponse:
    """列出 `backend/app/prompts/` 下的模板文件与版本。

    这里**不返回模板正文**：正文有几千字，而前端真正需要的是「有哪些任务、
    文件在不在、什么时候改的」。要正文时按任务单独取（`/prompts/{task}`）。
    """
    items = [PromptTaskInfo(**entry) for entry in prompt_store.entries()]
    missing = [f"{item.task}.{f.role}" for item in items for f in item.files if not f.exists]
    if missing:
        message = f"缺 {len(missing)} 个模板文件：{'、'.join(missing[:3])}"
    else:
        message = f"{len(items)} 个任务，模板均就位（改文件即生效，无需重启）"
    return PromptListResponse(items=items, directory=str(prompt_store.PROMPT_DIR), message=message)


@router.get("/prompts/{task}", response_model=PromptDetailResponse, summary="某个任务的提示词正文")
def get_prompt(task: str, _admin: User = Depends(require_admin)) -> PromptDetailResponse:
    """取某个任务的 system / user 正文，供对比页直接载入。"""
    if task not in prompt_store.TASKS:
        raise ApiError(404, "PROMPT_TASK_UNKNOWN", f"未知提示词任务：{task}")
    spec = prompt_store.TASKS[task]
    bodies = {role: prompt_store.load(task, role) for role in spec.roles}
    return PromptDetailResponse(
        task=task,
        label=spec.label,
        version=prompt_store.version_of(task),
        system=bodies.get("system", ""),
        user=bodies.get("user", ""),
    )


@router.post("/prompts/reload", response_model=PromptReloadResponse, summary="清空提示词缓存")
def reload_prompts(_admin: User = Depends(require_admin)) -> PromptReloadResponse:
    """手动清缓存。

    正常情况下用不到 —— 加载器按 mtime 判断，改了文件下一次请求就重读。
    留着是给「改的是符号链接 / 换了目录 / 文件系统 mtime 不更新」这类场景兜底。
    """
    cleared = prompt_store.reload()
    return PromptReloadResponse(cleared=cleared, message=f"已清空 {cleared} 条缓存，下次读取即最新")


@router.post("/compare-prompts", response_model=ComparePromptsResponse, summary="同一模型对比两套提示词")
def compare_prompts(
    payload: ComparePromptsRequest,
    _admin: User = Depends(require_admin),
) -> ComparePromptsResponse:
    """固定一个模型，把同一道题喂给两套 system 提示词，并排给出输出。

    为什么要固定模型：这个对比的变量只能有一个。模型也换、提示词也换，
    输出差异就归因不了 —— 而「改了提示词到底有没有用」正是这页要回答的问题。
    """
    try:
        provider = llm_providers.get_provider(payload.provider_id)
    except LLMError as exc:
        return ComparePromptsResponse(
            task=payload.task,
            items=[],
            any_ok=False,
            message=str(exc),
            how_to_fix=_NO_PROVIDER_HINT,
        )

    pairs = llm_compare.compare_prompts(
        variants=[(variant.label, variant.system) for variant in payload.variants],
        user=payload.prompt,
        provider_id=provider.id,
        temperature=payload.temperature,
    )

    lengths = {variant.label: len(variant.system) for variant in payload.variants}
    items = [
        PromptVariantResult(
            label=label,
            chars=lengths.get(label, 0),
            ok=outcome.ok,
            latency_ms=outcome.latency_ms,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            total_tokens=outcome.total_tokens,
            text=outcome.text,
            error=outcome.error,
            error_kind=outcome.error_kind,
        )
        for label, outcome in pairs
    ]

    ok_items = [item for item in items if item.ok]
    if not items:
        message = f"没有跑出结果。{_NO_PROVIDER_HINT}"
        how_to_fix: str | None = _NO_PROVIDER_HINT
    elif not ok_items:
        message = "两套提示词都调用失败，见各栏的错误说明"
        how_to_fix = "检查 API Key 是否有效、本地模型是否已启动（ollama list）"
    else:
        used = "、".join(f"{item.label} {item.latency_ms} ms" for item in ok_items)
        message = f"{provider.label}·{provider.model} 跑完 {len(ok_items)}/{len(items)} 套：{used}"
        how_to_fix = None

    return ComparePromptsResponse(
        task=payload.task,
        provider_id=provider.id,
        model=provider.model,
        items=items,
        any_ok=bool(ok_items),
        message=message,
        how_to_fix=how_to_fix,
    )
