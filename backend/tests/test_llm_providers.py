"""多模型 provider 与对比测试（B3/B4/B6）。

## 守什么

1. **旧配置必须继续能跑**。这是整个改动最大的风险：甲方那份 `.env` 只有
   `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` 三行。改成多 provider 后如果不做
   兼容，服务器上一升级所有大模型调用全挂。所以第一批用例就是「只有旧配置时
   仍然返回一个可用的 provider」。
2. **一个 provider 挂了不能整体失败**。混合环境（云端有 key、本地 Ollama 没启动）
   是常态，对比表要给成功那几行，而不是全红。
3. **token 未知时是 null 而非 0**。0 会被前端画成「不花 token」，是错误结论。
4. **环境变量读取**。pydantic-settings 不会把 .env 写回 os.environ，
   这条踩过（2026-11-15 实测 `LLM_PROVIDERS` 读不到），必须有用例守着。

## 为什么大量用 monkeypatch 改环境

provider 从 `.env` 读，而 `.env` 在这个仓库里有真实 key。测试不能依赖它 ——
既不能读，也不能写。所以统一用 `_env_map` 的替换来控制输入。
"""

from __future__ import annotations

import httpx
import pytest

from app.services import llm_compare, llm_providers
from app.services.llm import LLMError


@pytest.fixture(autouse=True)
def _reset_overrides():
    """每个用例前后都清掉 provider 的覆盖表，避免互相污染。

    覆盖表是 `_get` 的第一优先级（比 env/file 都高），
    上一个用例留下的值会让下一个用例读到错误的配置。
    """
    llm_providers.set_overrides(None)
    yield
    llm_providers.set_overrides(None)


def _use_env(monkeypatch, values: dict[str, str]) -> None:
    """把 provider 读到的配置固定成给定值。

    **两处都要处理**：`_env_map` 是数据源，`_OVERRIDES` 是优先级更高的覆盖表。
    只替换前者会被后者的残留值盖掉（实测用例互相污染）。
    """
    monkeypatch.setattr(llm_providers, "_env_map", lambda: dict(values))
    llm_providers.set_overrides(None)


# ---------------------------------------------------------------- 兼容旧配置


def test_legacy_single_model_still_works(monkeypatch):
    """只有旧的 LLM_* 三行时，仍要返回一个可用的 provider。

    这条是「服务器上那份旧 .env 不会被打挂」的守门用例。
    """
    _use_env(
        monkeypatch,
        {
            "LLM_BASE_URL": "https://api.deepseek.com",
            "LLM_MODEL": "deepseek-flash",
            "LLM_API_KEY": "sk-legacy",
        },
    )
    providers = llm_providers.list_providers()
    assert len(providers) == 1
    provider = providers[0]
    assert provider.id == llm_providers.LEGACY_PROVIDER_ID
    assert provider.model == "deepseek-flash"
    assert provider.api_key == "sk-legacy"
    assert llm_providers.has_multiple() is False


def test_no_config_returns_empty(monkeypatch):
    """什么都没配时返回空列表，而不是报错 —— 前端要能画出"去配置"的提示。"""
    _use_env(monkeypatch, {})
    assert llm_providers.list_providers() == []


def test_get_provider_raises_when_empty(monkeypatch):
    """真去取模型时没配才报 not_configured。"""
    _use_env(monkeypatch, {})
    with pytest.raises(LLMError) as exc:
        llm_providers.get_provider()
    assert exc.value.kind == "not_configured"


# ---------------------------------------------------------------- 多 provider


def _multi_env() -> dict[str, str]:
    return {
        "LLM_BASE_URL": "https://api.deepseek.com",
        "LLM_MODEL": "deepseek-flash",
        "LLM_API_KEY": "sk-legacy",
        "LLM_PROVIDERS": "fast,local-qwen",
        "LLM_FAST_BASE_URL": "https://api.deepseek.com",
        "LLM_FAST_MODEL": "deepseek-flash",
        "LLM_FAST_API_KEY": "sk-1",
        "LLM_FAST_LABEL": "快的那个",
        "LLM_LOCAL_QWEN_BASE_URL": "http://127.0.0.1:11434/v1",
        "LLM_LOCAL_QWEN_MODEL": "qwen2.5:3b",
    }


def test_multiple_providers_listed_in_order(monkeypatch):
    """顺序即 LLM_PROVIDERS 里写的顺序，前端下拉按这个排。"""
    _use_env(monkeypatch, _multi_env())
    providers = llm_providers.list_providers()
    assert [p.id for p in providers] == ["fast", "local-qwen"]
    assert llm_providers.has_multiple() is True


# ---------------------------------------------------------------- 展示用模型名（2026-11-24）


def test_default_model_name_follows_providers_not_legacy(monkeypatch):
    """自述的模型名必须是**实际会被调用**的那个，而不是旧单模型配置。

    2026-11-24 实测：`.env` 里遗留 `LLM_MODEL=deepseek-flash`，
    但 `LLM_PROVIDERS` 第一个是 qwen-cloud（`get_provider(None)` 返回它），
    于是 `/vision/capabilities` 自述 deepseek-flash、真实答复却标 qwen3.7-plus。
    """
    _use_env(
        monkeypatch,
        {
            "LLM_BASE_URL": "https://api.deepseek.com",
            "LLM_MODEL": "old-legacy-model",  # 旧配置，实际不会被调用
            "LLM_API_KEY": "sk-legacy",
            "LLM_PROVIDERS": "qwen",
            "LLM_QWEN_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "LLM_QWEN_MODEL": "qwen3.7-plus",
            "LLM_QWEN_API_KEY": "sk-qwen",
        },
    )
    assert llm_providers.default_model_name() == "qwen3.7-plus"
    # 与真实调用路径一致，防止只改一半
    assert llm_providers.get_provider(None).model == "qwen3.7-plus"


def test_default_model_name_is_none_when_nothing_configured(monkeypatch):
    """没配任何模型时返回 None（而不是抛异常）—— 纯粹的自述接口不该打成 500。"""
    _use_env(monkeypatch, {})
    assert llm_providers.default_model_name() is None


def test_vision_model_name_skips_text_only_provider(monkeypatch):
    """识图自述必须与 `get_vision_provider()` 的挑选一致：跳过纯文本模型。"""
    _use_env(
        monkeypatch,
        {
            "LLM_PROVIDERS": "text-only,qwen",
            "LLM_TEXT_ONLY_BASE_URL": "https://api.deepseek.com",
            "LLM_TEXT_ONLY_MODEL": "deepseek-v4-pro",  # 已知纯文本
            "LLM_TEXT_ONLY_API_KEY": "sk-1",
            "LLM_QWEN_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "LLM_QWEN_MODEL": "qwen3.7-plus",  # 支持视觉
            "LLM_QWEN_API_KEY": "sk-qwen",
        },
    )
    assert llm_providers.vision_model_name() == "qwen3.7-plus"
    assert llm_providers.vision_model_name() == llm_providers.get_vision_provider().model


def test_vision_model_name_is_none_without_multimodal(monkeypatch):
    """一个支持视觉的都没有时返回 None，而不是报错。"""
    _use_env(
        monkeypatch,
        {
            "LLM_PROVIDERS": "text-only",
            "LLM_TEXT_ONLY_BASE_URL": "https://api.deepseek.com",
            "LLM_TEXT_ONLY_MODEL": "deepseek-v4-pro",
            "LLM_TEXT_ONLY_API_KEY": "sk-1",
        },
    )
    assert llm_providers.vision_model_name() is None


def test_label_can_be_overridden(monkeypatch):
    """LLM_<ID>_LABEL 能自定义显示名；不配则查内置映射。"""
    _use_env(monkeypatch, _multi_env())
    providers = {p.id: p for p in llm_providers.list_providers()}
    assert providers["fast"].label == "快的那个"
    assert providers["local-qwen"].label == "千问（本地 Ollama）"


def test_local_flag_detected_from_base_url(monkeypatch):
    """本地标记决定对比表里「不花钱」那一列，不能判错。"""
    _use_env(monkeypatch, _multi_env())
    providers = {p.id: p for p in llm_providers.list_providers()}
    assert providers["fast"].is_local is False
    assert providers["local-qwen"].is_local is True


def test_incomplete_provider_is_skipped_not_fatal(monkeypatch):
    """配了 id 但缺三件套：跳过它，其余照常。

    整体报错会导致「加了半个 provider 就把全站搞挂」。
    """
    env = _multi_env()
    env["LLM_PROVIDERS"] = "fast,half-done,local-qwen"
    # half-done 只有 model，没有 base_url
    env["LLM_HALF_DONE_MODEL"] = "some-model"
    _use_env(monkeypatch, env)

    providers = llm_providers.list_providers()
    assert [p.id for p in providers] == ["fast", "local-qwen"]


def test_unknown_provider_id_falls_back(monkeypatch):
    """请求一个不存在的 provider id 时回退到第一个，而不是报错。

    那个 id 可能来自用户上次的选择，而那个 provider 后来被删了。
    报错会让整个页面打不开。
    """
    _use_env(monkeypatch, _multi_env())
    provider = llm_providers.get_provider("已经删掉的模型")
    assert provider.id == "fast"


# ---------------------------------------------------------------- chat_url


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("https://api.deepseek.com", "https://api.deepseek.com/chat/completions"),
        ("https://api.deepseek.com/", "https://api.deepseek.com/chat/completions"),
        # 已经带 /v1 的（百炼、Ollama 常见写法）不能重复拼
        ("http://127.0.0.1:11434/v1", "http://127.0.0.1:11434/v1/chat/completions"),
        # 用户直接填了完整端点
        (
            "https://x.com/v1/chat/completions",
            "https://x.com/v1/chat/completions",
        ),
    ],
)
def test_chat_url_tolerates_both_v1_styles(base_url: str, expected: str) -> None:
    """带不带 /v1 都要能拼对 —— 让人去记「该不该带 /v1」只会出错。"""
    provider = llm_providers.Provider(
        id="t", label="t", base_url=base_url, model="m"
    )
    assert provider.chat_url == expected


# ---------------------------------------------------------------- 视觉模型选择


def test_vision_prefers_capable_provider(monkeypatch):
    """指定的 provider 不支持图片时，自动换成支持的。

    用户选了 deepseek-pro 再传图，直接发会拿到上游的英文 400，看不懂。
    """
    env = _multi_env()
    env["LLM_PROVIDERS"] = "text-only,vision-ok"
    env["LLM_TEXT_ONLY_BASE_URL"] = "https://api.deepseek.com"
    env["LLM_TEXT_ONLY_MODEL"] = "deepseek-v4-pro"
    env["LLM_VISION_OK_BASE_URL"] = "https://api.deepseek.com"
    env["LLM_VISION_OK_MODEL"] = "deepseek-flash"
    _use_env(monkeypatch, env)

    picked = llm_providers.get_vision_provider("text-only")
    assert picked.id == "vision-ok"


def test_vision_error_when_none_capable(monkeypatch):
    """一个视觉模型都没有时，报错要说清怎么办。"""
    env = _multi_env()
    env["LLM_PROVIDERS"] = "text-only"
    env["LLM_TEXT_ONLY_BASE_URL"] = "https://api.deepseek.com"
    env["LLM_TEXT_ONLY_MODEL"] = "deepseek-v4-pro"
    _use_env(monkeypatch, env)

    with pytest.raises(LLMError) as exc:
        llm_providers.get_vision_provider()
    assert "图片" in str(exc.value)


# ---------------------------------------------------------------- 对比服务


class _FakeResponse:
    def __init__(self, status: int, payload: dict | None = None, text: str = "") -> None:
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _patch_client(monkeypatch, handler):
    """把 httpx.Client 换成只回预设响应的假客户端。"""

    class _FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> None:
            return None

        def post(self, url, **kwargs):
            return handler(url, kwargs)

    monkeypatch.setattr(llm_compare.httpx, "Client", _FakeClient)


def test_compare_reports_tokens_and_latency(monkeypatch):
    """正常路径：token 与耗时都要落到结果里。"""

    def handler(url, kwargs):
        model = kwargs["json"]["model"]
        return _FakeResponse(
            200,
            {
                "choices": [{"message": {"content": f"{model} 的回答"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            },
        )

    _use_env(monkeypatch, _multi_env())
    _patch_client(monkeypatch, handler)

    results = llm_compare.compare(system="s", user="u")
    assert len(results) == 2
    assert all(r.ok for r in results)
    assert all(r.total_tokens == 30 for r in results)
    assert all(r.latency_ms >= 0 for r in results)


def test_compare_keeps_missing_usage_as_none(monkeypatch):
    """端点不返回 usage 时是 None，不能变成 0。

    0 会被前端画成「不花 token」，是个错误结论。
    """

    def handler(url, kwargs):
        return _FakeResponse(200, {"choices": [{"message": {"content": "ok"}}]})

    _use_env(monkeypatch, _multi_env())
    _patch_client(monkeypatch, handler)

    results = llm_compare.compare(system="s", user="u")
    assert all(r.ok for r in results)
    assert all(r.total_tokens is None for r in results)


def test_one_failure_does_not_break_others(monkeypatch):
    """一个 provider 挂了，其他结果照常给 —— 混合环境是常态。"""

    def handler(url, kwargs):
        model = kwargs["json"]["model"]
        if model == "qwen2.5:3b":
            raise httpx.ConnectError("connection refused")
        return _FakeResponse(
            200,
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"total_tokens": 5},
            },
        )

    _use_env(monkeypatch, _multi_env())
    _patch_client(monkeypatch, handler)

    results = llm_compare.compare(system="s", user="u")
    assert len(results) == 2
    ok_items = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]
    assert len(ok_items) == 1
    assert len(failed) == 1
    assert failed[0].error_kind == "network"
    assert failed[0].provider_id == "local-qwen"


def test_http_error_classified(monkeypatch):
    """4xx 归 invalid_response、5xx 归 network，前端据此给不同建议。"""

    def handler(url, kwargs):
        if kwargs["json"]["model"] == "qwen2.5:3b":
            return _FakeResponse(404, None, "model not found")
        return _FakeResponse(503, None, "upstream down")

    _use_env(monkeypatch, _multi_env())
    _patch_client(monkeypatch, handler)

    results = {r.provider_id: r for r in llm_compare.compare(system="s", user="u")}
    assert results["local-qwen"].error_kind == "invalid_response"
    assert results["fast"].error_kind == "network"


def test_bad_response_shape_classified(monkeypatch):
    """结构不对时归 invalid_response，不能抛到外层。"""

    def handler(url, kwargs):
        return _FakeResponse(200, {"unexpected": "shape"})

    _use_env(monkeypatch, _multi_env())
    _patch_client(monkeypatch, handler)

    results = llm_compare.compare(system="s", user="u")
    assert all(r.error_kind == "invalid_response" for r in results)
    assert all(not r.ok for r in results)


# ---------------------------------------------------------------- 视觉能力判定


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        # 百炼 2026-11 官方推荐的三档，全部支持图像输入
        ("qwen3.7-plus", True),
        ("qwen3.8-flash", True),
        ("qwen3.8-max", True),
        # 千问 VL 系列四种命名都要认
        ("qwen-vl-max", True),
        ("qwen3-vl-plus", True),
        ("qwen2.5-vl-7b-instruct", True),
        ("qwen3.5-omni-flash", True),
        # 明确不支持图像，不能被 flash/plus 之类的词误伤
        ("qwen-max", False),
        ("qwen-long", False),
        ("qwen-mt-plus", False),
        ("qwen-coder-flash", False),
        ("qwen3-embedding-8b", False),
        ("deepseek-v4-pro", False),
        # 实测 deepseek-flash 能读图
        ("deepseek-flash", True),
    ],
)
def test_vision_capability_by_model_name(model: str, expected: bool) -> None:
    """按模型名判视觉能力，覆盖百炼 2026-11 的新旧两套命名。

    ## 为什么这条必须钉住

    原判据是 `"flash" in model or "qwen-vl" in model`，只认两种老名字。
    百炼改了命名规则后（`qwen3-vl-plus` 中间多一个 3、`qwen3.7-plus` 完全不带 vl），
    照着官方推荐去配会被判成「不支持视觉」—— 表现是
    「配了多模态模型，页面上识图按钮还是灰的」，而且没有任何报错。

    ## 两个方向的误判各有代价

    - 误判 True：传图拿到上游 400 `invalid content type`
    - 误判 False：明明能用的模型被判成不能用，**更难排查**（静默降级）

    所以 `qwen-max`（老 32k 纯文本）这条尤其重要：
    如果规则写成 `qwen-?(plus|max|flash)` 就会把它误判成支持视觉。
    """
    assert llm_providers._looks_multimodal(model) is expected


def test_vision_flag_overrides_model_name(monkeypatch):
    """显式配 LLM_<ID>_VISION 时以配置为准，不管模型名怎么起。

    用途：上游哪天上了个新名字，或某个模型临时下线了视觉能力，
    改 .env 就行，不用改代码等发版。
    """
    env = {
        "LLM_PROVIDERS": "cloud",
        "LLM_CLOUD_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "LLM_CLOUD_MODEL": "qwen3.7-plus",
        "LLM_CLOUD_API_KEY": "sk-x",
        "LLM_CLOUD_VISION": "0",
    }
    _use_env(monkeypatch, env)
    provider = llm_providers.list_providers()[0]
    assert provider.supports_vision is False, "显式关掉就必须是 False"

    env["LLM_CLOUD_VISION"] = "1"
    _use_env(monkeypatch, env)
    provider = llm_providers.list_providers()[0]
    assert provider.supports_vision is True
