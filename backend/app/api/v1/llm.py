"""大模型 provider 与对比接口（B3/B4/B6）。

## 三个端点各管一件事

| 端点 | 用途 |
|---|---|
| `GET /llm/providers` | 列出可用模型，前端画下拉；**同时给出为什么不可用** |
| `POST /llm/compare` | 同一道题跑多个模型，返回逐条 token/耗时 |
| `GET /llm/health` | 逐个探活（真发一个小请求），用于「能不能用」的自检 |

## B6 的核心：不可用时必须说清怎么办

原话要求「模型不可用（无 Key / Ollama 未启动）时有明确提示与降级说明，不报 500」。

所以这里所有失败都转成结构化信息：
`error_kind` 区分 `not_configured` / `network` / `invalid_response`，
前端按 kind 给不同的修复建议，而不是统一弹「请求失败」。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user
from app.models.user import User
from app.schemas.llm import (
    CompareItem,
    CompareRequest,
    CompareResponse,
    ProviderInfo,
    ProviderListResponse,
)
from app.services import llm_compare, llm_providers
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
