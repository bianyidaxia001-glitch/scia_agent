"""云端 vs 本地模型对比（B4）。

## 需求方要的是什么

原话：「**两个对比一下**，因为本地的没有 token 消耗，不花钱」。

所以对比表的核心不是「谁更聪明」，而是**成本**：
同一道题花多少 token、多少秒、算不算钱。质量评分不是必需的 ——
真要评质量只能靠人打分，自动化评分没有可信依据。

## 为什么必须真跑，不能估算

token 数不能按字数折算：中英混排、复述、思考模式都会改变实际用量。
实测同一句「用一句话解释双重差分法」：

| 模型 | prompt | completion | 合计 | 耗时 |
|---|---|---|---|---|
| deepseek-flash | 36 | 70 | **106** | 1.4 s |
| deepseek-v4-pro | 89 | 149 | **238** | 3.3 s |

差 2.2 倍。这个数只能来自真实响应里的 `usage` 字段。

## 并发还是串行

**串行**。并发会让两个请求抢带宽，测出的耗时互相污染 ——
而「耗时」正是这张表要展示的两列之一。串行的代价是总时间翻倍，
但对比任务本来就是「点一下等几秒」的交互，可以接受。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import get_settings
from app.services.llm_providers import Provider, get_provider, list_providers

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ComparisonOutcome:
    """一个模型的对比结果。失败也要占一行 —— 只显示成功的那一边最误导。"""

    provider_id: str
    label: str
    model: str
    is_local: bool
    ok: bool
    latency_ms: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    text: str = ""
    error: str = ""
    error_kind: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "label": self.label,
            "model": self.model,
            "is_local": self.is_local,
            "ok": self.ok,
            "latency_ms": self.latency_ms,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "text": self.text,
            "error": self.error,
            "error_kind": self.error_kind,
        }


def _run_one(
    provider: Provider,
    *,
    system: str,
    user: str,
    temperature: float,
    timeout: float,
) -> ComparisonOutcome:
    """跑单个 provider。任何异常都收成一行失败结果，不往外抛。"""
    outcome = ComparisonOutcome(
        provider_id=provider.id,
        label=provider.label,
        model=provider.model,
        is_local=provider.is_local,
        ok=False,
    )

    headers = {"Content-Type": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    body: dict[str, Any] = {
        "model": provider.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
    }
    # 对比页也关思考：否则云端千问那栏会因为 reasoning 而显得又慢又贵，
    # 而本地模型没有 reasoning —— 这条对比就不公平了。
    if provider.disable_thinking:
        body["enable_thinking"] = False

    started = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            response = client.post(provider.chat_url, headers=headers, json=body)
        outcome.latency_ms = int((time.perf_counter() - started) * 1000)
    except httpx.HTTPError as exc:
        outcome.latency_ms = int((time.perf_counter() - started) * 1000)
        outcome.error = f"请求失败：{exc}"
        outcome.error_kind = "network"
        return outcome

    if response.status_code >= 400:
        outcome.error = f"HTTP {response.status_code}：{response.text[:200]}"
        outcome.error_kind = "network" if response.status_code >= 500 else "invalid_response"
        return outcome

    try:
        payload = response.json()
        choice = payload["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        outcome.error = "响应结构不符合 OpenAI 兼容格式"
        outcome.error_kind = "invalid_response"
        return outcome

    usage = payload.get("usage") or {}
    outcome.prompt_tokens = _maybe_int(usage.get("prompt_tokens"))
    outcome.completion_tokens = _maybe_int(usage.get("completion_tokens"))
    outcome.total_tokens = _maybe_int(usage.get("total_tokens"))
    # 有些自建端点不给 usage —— 那就 null 而不是 0。
    # 0 会被前端画成「不花 token」，是个错误结论；null 只表示「没测到」。
    outcome.text = str(choice.get("content") or "").strip()
    outcome.ok = True
    return outcome


def _maybe_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def compare(
    *,
    system: str,
    user: str,
    provider_ids: list[str] | None = None,
    temperature: float = 0.2,
    timeout: float | None = None,
) -> list[ComparisonOutcome]:
    """让多个 provider 依次回答同一题，返回逐条结果。

    `provider_ids` 为空时对比**全部**已配置的 provider ——
    「两个对比一下」是最小要求，能配几个就对比几个更像一张真表。
    """
    targets: list[Provider]
    if provider_ids:
        targets = [get_provider(pid) for pid in provider_ids]
    else:
        targets = list_providers()

    limit = timeout if timeout is not None else float(get_settings().LLM_TIMEOUT_SECONDS)
    results: list[ComparisonOutcome] = []
    for provider in targets:
        logger.info("对比：调用 %s（%s）", provider.id, provider.model)
        results.append(
            _run_one(provider, system=system, user=user, temperature=temperature, timeout=limit)
        )
    return results


def compare_prompts(
    *,
    variants: list[tuple[str, str]],
    user: str,
    provider_id: str | None = None,
    temperature: float = 0.0,
    timeout: float | None = None,
) -> list[tuple[str, ComparisonOutcome]]:
    """同一个模型、同一道题，跑**两套 system 提示词**（S4-1）。

    与 `compare` 的区别：那边比模型（每题跑一个模型），这边比提示词（每套跑一次
    同一个模型）。**必须固定模型**，否则「回答不一样」到底是提示词还是模型造成的
    说不清 —— 这个功能存在的意义就在于只让提示词这一个变量变。

    失败照旧收成一行，不往外抛：一边模板写坏了，另一边仍然要给出结果。
    """
    provider = get_provider(provider_id)
    limit = timeout if timeout is not None else float(get_settings().LLM_TIMEOUT_SECONDS)
    results: list[tuple[str, ComparisonOutcome]] = []
    for label, system in variants:
        logger.info("提示词对比：%s（%s / %s）", label, provider.id, provider.model)
        outcome = _run_one(provider, system=system, user=user, temperature=temperature, timeout=limit)
        # 用元组带上「这是哪一套提示词」：两边的 provider 相同，outcome.label 区分不出来。
        results.append((label, outcome))
    return results
