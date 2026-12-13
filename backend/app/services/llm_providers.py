"""大模型 provider 注册表（B3/B4）。

## 要解决的问题

原来只有一组全局配置：`LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`。
一个进程只能用一个模型。

11.15 会议要求「三个模型并存并可切换：DeepSeek、云端千问、本地千问」，
还要能「云端 vs 本地对比，显示 token 消耗 / 耗时差异」。

## 硬约束：服务器上那份旧 .env 必须继续能跑

这是本次改动最大的风险。甲方拿到压缩包、或在服务器上已经配好 `LLM_*` 三行，
如果我要求「必须改成多 provider 格式」，一升级整个系统全挂 ——
所有大模型调用都报 `not_configured`。

所以：**多 provider 配置缺失时，自动用 `LLM_*` 合成一个 `default` provider**。
旧配置照常工作，只是没有切换能力。

## 为什么用「逗号分隔的一行式」配置而不是 JSON

`.env` 里塞 JSON 需要处理引号转义，运维一改就错。用固定字段 + 编号后缀：

```
LLM_PROVIDERS=deepseek-flash,deepseek-pro,qwen-cloud,local-qwen
LLM_DEEPSEEK_FLASH_BASE_URL=...
LLM_DEEPSEEK_FLASH_MODEL=...
```

编号后缀由 provider id 大写、连字符换下划线得到。多写一个 provider 只需加三行，
不用碰代码。

## 为什么 chat 层只认「端点 + 模型 + key」三件事

DeepSeek、百炼上的千问、本机 Ollama 都提供 OpenAI 兼容的
`/v1/chat/completions`，差别只在这三个值。所以不需要为每家写适配器 ——
写适配器只会把「base_url 该填哪个」这个唯一的真问题藏起来。
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass

from app.core.config import get_settings


logger = logging.getLogger(__name__)

def _env_map() -> dict[str, str]:
    """读 .env 里的键值对。

    ## 为什么不用 os.getenv

    pydantic-settings 读 `.env` 后**只填进 Settings 对象的已知字段，
    不会写回 `os.environ`**。而 `LLM_PROVIDERS` / `LLM_<ID>_*` 是动态键，
    没法在 Settings 里预先声明（每个用户配的 provider 名都不一样）。
    所以这里直接读文件。

    实测（2026-11-15）：`os.environ` 里既没有 `LLM_BASE_URL` 也没有
    `LLM_PROVIDERS`，但 `settings.LLM_MODEL` 有值 —— 就是这个原因。

    优先级：真实环境变量 > 项目根 .env > backend/.env。
    容器部署时通常用真实环境变量覆盖文件，这样能生效。
    """
    values: dict[str, str] = {}

    # 文件先读（优先级低），环境变量后覆盖（优先级高）
    for path in _env_files():
        try:
            for raw in path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if not key:
                    continue
                # 去掉值两端成对引号，与 dotenv 行为一致
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                values[key] = value
        except OSError:
            continue

    # 环境变量**存在即覆盖**，空值也算。
    #
    # 这不是随手写的：`tests/conftest.py` 靠 `os.environ["LLM_BASE_URL"] = ""`
    # 来保证「未配置时明确拒绝」这类用例不依赖开发者本地 .env。
    # 如果这里写成「空值跳过」，那套隔离就失效了 —— 53 个用例会集体失败
    # （2026-11-15 实测），而且失败原因看起来像功能坏了，极难定位。
    #
    # 生产环境同样需要这个语义：容器里 `-e LLM_BASE_URL=` 应该能显式关掉模型，
    # 而不是被 .env 兜回来。
    # 前缀放宽到 `MCP_`（2026-12-13 修）：`mcp_client.load_servers()` **复用**本函数，
    # 而 MCP 的 server 配置（`MCP_SERVERS` / `MCP_<ID>_COMMAND` …）同样是动态键。
    # 只覆盖 `LLM_` 时会出现一个不对称：容器里 `-e LLM_MODEL=` 能改模型，
    # 但 `-e MCP_SERVERS=` 改不动（被 .env 兜回来），且不报错 —— 静默失效。
    for key, value in os.environ.items():
        if key.startswith(("LLM_", "MCP_")):
            values[key] = value

    # 最后一层：**Settings 对象上的值优先级最高**。
    #
    # 原因：既有测试（`test_llm_json` / `test_p0_hardening` 等）用
    # `monkeypatch.setattr(settings, "LLM_BASE_URL", "http://mock.local/v1")`
    # 来指向桩服务。它们不碰环境变量也不碰文件 —— 只改 Settings 实例。
    #
    # 如果 provider 层只看 env/file，这些测试的桩配置会被忽略，请求真的打到
    # 外网（或因为读到本机 .env 而走向另一套配置），表现为「测试莫名其妙成功」
    # 或「明明配了桩服务却说未配置」。2026-11-15 实测有 17 个用例因此失败。
    #
    # 把 Settings 放最后覆盖，等于承认「代码里显式设过的值」比「文件里的」优先，
    # 这也是 pydantic-settings 本身的优先级顺序（init > env > file）。
    try:
        settings = get_settings()
        for key in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
            value = getattr(settings, key, None)
            if value is not None:
                values[key] = str(value)
    except Exception:  # pragma: no cover - 配置本身有问题时不阻断 provider 枚举
        logger.debug("读取 Settings 覆盖值时失败，使用 env/file 的值", exc_info=True)

    return values


def _env_files():
    """按优先级从低到高返回 .env 路径。"""
    from pathlib import Path

    from app.core.config import BACKEND_DIR, PROJECT_ROOT

    return [PROJECT_ROOT / ".env", BACKEND_DIR / ".env"]


def _get(key: str, default: str = "") -> str:
    override = _OVERRIDES.get(key)
    if override is not None:
        return override.strip()
    return _env_map().get(key, default).strip()


#: 旧配置合成的 provider 的 id。前端不显示它，只在没有多 provider 时兜底。
LEGACY_PROVIDER_ID = "default"


@dataclass(slots=True, frozen=True)
class Provider:
    """一个大模型端点。"""

    id: str
    label: str
    base_url: str
    model: str
    api_key: str = ""
    #: 是否支持图片输入。判据是模型本身的能力，不由用户配 ——
    #: 配成 true 但模型不支持，只会在发图时拿到 400。
    supports_vision: bool = False
    #: 是否本地部署（决定对比表里「有无 token 费用」那一列）
    is_local: bool = False
    #: 请求体里能不能带 `max_tokens`。
    #:
    #: 这一项是**按端点**而不是按模型定的：DeepSeek V4.1-Flash 的兼容端点
    #: 对任何 max_tokens 值都返回 500 internal_error（不带就正常），
    #: 而百炼千问与 Ollama 都正常接受该字段。
    #: 早先为了绕开 DeepSeek 的问题，代码对所有 provider 都不发这个字段 ——
    #: 结果是「输出偏少」的问题被锁死在模型默认值上，换个能控长度的端点也放不大量。
    supports_max_tokens: bool = True
    #: 请求体里要不要显式关掉「思考模式」（`enable_thinking: false`）。
    #:
    #: ## 为什么需要这一项（2026-11-16 实测）
    #:
    #: 千问 3.x 的 Plus/Max/Flash 是**混合思考模型**：默认先输出一大段
    #: `reasoning_content`，再给正式答案。实测同一条问题：
    #:
    #: | 方案 | reasoning | 总 token |
    #: |---|---|---|
    #: | 不传（默认） | 1527 字 | 2050 |
    #: | `enable_thinking: false` | **0 字** | 1338 |
    #:
    #: 后果是「生成讲解稿」从 7—9 秒变成 47 秒、token 涨 2.7 倍，
    #: 而且 reasoning token 实打实扣额度。演示时每点一次生成就要等近一分钟。
    #:
    #: ## 为什么不能全局都加
    #:
    #: - DeepSeek 兼容端点对未知字段宽容度低，历史上 `max_tokens` 就曾一律 500
    #: - Ollama 走的是自己的 OpenAI 兼容层，`qwen3-vl:8b-instruct` 本身就不是
    #:   思考模型，多传一个字段没有收益
    #:
    #: 所以**只对「云端千问」打开**：域名含 dashscope / maas.aliyuncs.com，
    #: 且不是本地地址。可用 `LLM_<ID>_DISABLE_THINKING=1/0` 强制覆盖。
    disable_thinking: bool = False

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model)

    @property
    def chat_url(self) -> str:
        """拼出 chat completions 端点。

        容忍用户在 base_url 里已经写了 `/v1` 或漏了它：
        两种写法都很常见，让人去记「该不该带 /v1」只会出错。
        """
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"


def _label_of(provider_id: str) -> str:
    """给 provider 一个有意义的显示名，不额外加配置项。"""
    known = {
        "deepseek-flash": "DeepSeek Flash",
        "deepseek-pro": "DeepSeek V4 Pro",
        "qwen-cloud": "千问（云端百炼）",
        "local-qwen": "千问（本地 Ollama）",
    }
    return known.get(provider_id, provider_id)


def _legacy_provider() -> Provider | None:
    """用旧的 LLM_* 三件套合成一个 provider。未配置则返回 None。

    **读 `_get` 而不是 `settings.llm_configured`**：两者数据源该统一。
    早先这里读 settings，导致测试注入 `_env_map` 后仍拿不到配置 ——
    运行期看不出差别（两者最终都来自同一个 .env），但它让「兼容旧配置」
    这条最重要的性质变得不可测。现在两条路都走 `_env_map`。
    """
    base_url = _get("LLM_BASE_URL")
    model = _get("LLM_MODEL")
    if not base_url or not model:
        return None
    return Provider(
        id=LEGACY_PROVIDER_ID,
        label=_label_of(model),
        base_url=base_url,
        model=model,
        api_key=_get("LLM_API_KEY"),
        supports_vision="flash" in model.lower(),
        is_local="localhost" in base_url or "127.0.0.1" in base_url,
        supports_max_tokens=_supports_max_tokens(LEGACY_PROVIDER_ID, base_url, model),
        disable_thinking=_should_disable_thinking(LEGACY_PROVIDER_ID, base_url),
    )


def _provider_from_env(provider_id: str) -> Provider | None:
    """按 provider id 读三件套。缺 base_url 或 model 就当作没配。"""
    prefix = "LLM_" + provider_id.upper().replace("-", "_")
    base_url = _get(f"{prefix}_BASE_URL")
    model = _get(f"{prefix}_MODEL")
    if not base_url or not model:
        return None

    api_key = _get(f"{prefix}_API_KEY")
    # 视觉能力：环境变量可显式覆盖，否则按模型名猜。
    raw_vision = _get(f"{prefix}_VISION").lower()
    if raw_vision in ("1", "true", "yes"):
        supports_vision = True
    elif raw_vision in ("0", "false", "no"):
        supports_vision = False
    else:
        supports_vision = _looks_multimodal(model)

    is_local = any(
        token in base_url for token in ("localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal")
    )
    return Provider(
        id=provider_id,
        # 允许用 LLM_<ID>_LABEL 自定义显示名，不填则查内置映射
        label=_get(f"{prefix}_LABEL") or _label_of(provider_id),
        base_url=base_url,
        model=model,
        api_key=api_key,
        supports_vision=supports_vision,
        is_local=is_local,
        supports_max_tokens=_supports_max_tokens(provider_id, base_url, model),
        disable_thinking=_should_disable_thinking(provider_id, base_url),
    )


# 明确不支持图像输入的模型家族。命中即判 false。
# 这些都不是"猜"，是查过官方模型规格的：
# - qwen-long 10M 上下文，只支持文本
# - qwen-mt / qwen-coder / *-character 是专用模型，不收图像
# - deepseek-v4-pro 实测只支持 text（deepseek-flash 才支持 image）
_VISION_NO = (
    "qwen-long",
    "qwen-mt",
    "qwen-coder",
    "-character",
    "embedding",
    "rerank",
    "deepseek-v4-pro",
    "deepseek-r1",
)

# 第三方模型里已知支持视觉的片段
_VISION_YES_OTHER = ("gpt-4", "gpt-5", "claude", "gemini", "glm-4v", "glm-5")


def _looks_multimodal(model: str) -> bool:
    """按模型名猜它收不收图像输入，猜不准则返回 False。

    ## 为什么需要这个函数（而不是原来的一行判断）

    原实现是 `"flash" in model or "qwen-vl" in model`，只覆盖了两种老命名。
    2026-11 百炼的模型命名已经变成「主版本号 + 档位」：

    | 模型 | 原判据 | 实际 |
    |---|---|---|
    | `qwen-vl-max` | True | 支持 ✓ |
    | `qwen3-vl-plus` | **False** ✗ | 支持（`qwen3-vl` 中间多了个 3，`"qwen-vl"` 匹配不到） |
    | `qwen3.7-plus` | **False** ✗ | 支持（官方明确 Plus/Max/Flash 三档都收图像） |
    | `qwen3.8-flash` | True | 支持 ✓ |

    也就是说：**照着百炼当前的推荐去配，很可能被判成"不支持视觉"**，
    表现是「配了多模态模型，但页面上识图按钮还是灰的」。

    ## 判断顺序（不能换）

    1. 先排除明确不支持的 —— `deepseek-v4-pro` 必须排在 `flash` 规则之前，
       否则将来 DeepSeek 出个 `deepseek-v4-pro-flash` 就会被误判成支持图像
    2. 千问 VL 系列：兼容 `qwen-vl` / `qwen2.5-vl` / `qwen3-vl` / `qwen3.5-vl`
    3. 带**版本号**的千问 plus/max/flash/omni —— 官方 2026-11 起三档全支持图像。
       **必须要求版本号**：不带版本的老 `qwen-max` 是 32k 纯文本模型，
       若写成 `qwen-?(plus|max|flash)` 会把它误判成支持视觉
    4. flash 系列（deepseek-flash 实测能读图）
    5. 第三方已知多模态

    猜错成 True 的代价是用户传图拿到上游 400；猜错成 False 的代价是
    「明明能用的模型被判成不能用」，后者更难排查，所以这份规则宁可覆盖全一点。
    两条路都可以用 `LLM_<ID>_VISION=1/0` 强制覆盖。
    """
    m = model.lower()
    if any(token in m for token in _VISION_NO):
        return False
    if "qwen-vl" in m or re.search(r"qwen[\d.]*-vl", m):
        return True
    if re.search(r"qwen\d+(?:\.\d+)?-(?:plus|max|flash|omni)", m):
        return True
    if "flash" in m:
        return True
    if any(token in m for token in _VISION_YES_OTHER):
        return True
    return False


# 云端千问（百炼）的域名特征。命中即认为它收 `enable_thinking`。
_DASHSCOPE_HOSTS = ("dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", ".maas.aliyuncs.com")


def _should_disable_thinking(provider_id: str, base_url: str) -> bool:
    """这个端点要不要显式关掉思考模式。

    ## 判据只看域名，不看模型名

    模型名是用户自己在 `LLM_PROVIDERS` 里配的，随时可能改；域名是端点的固有属性。
    而且 `qwen3.7-plus` / `qwen3.8-max` / `qwen3.7-flash` 这些名字里
    没有任何一个稳定标记能说明「它是混合思考模型」—— 官方是整条产品线都这样。

    ## 只对百炼打开

    - DeepSeek 兼容端点对未知字段宽容度低（历史上 `max_tokens` 就一律 500），不碰
    - Ollama 的 `qwen3-vl:8b-instruct` 本身不是思考模型，传了没收益

    ## 允许环境变量覆盖

    `LLM_<ID>_DISABLE_THINKING=1/0` 显式指定。上游哪天改了默认值，
    或者某个模型不适合关思考，改 `.env` 即可，不用改代码。
    """
    prefix = "LLM_" + provider_id.upper().replace("-", "_")
    forced = _get(f"{prefix}_DISABLE_THINKING").lower()
    if forced in ("1", "true", "yes"):
        return True
    if forced in ("0", "false", "no"):
        return False
    host = base_url.lower()
    return any(token in host for token in _DASHSCOPE_HOSTS)


def _supports_max_tokens(provider_id: str, base_url: str, model: str) -> bool:
    """判断该端点接不接受请求体里的 `max_tokens`。

    ## 依据

    实测（2026-11-15）：DeepSeek 的 OpenAI 兼容端点对任何 `max_tokens` 值都回
    500 internal_error，不带该参数则正常返回。百炼千问与 Ollama 都正常接受。

    ## 为什么按域名判而不是按 provider 名判

    provider 名是用户自己配的（`LLM_PROVIDERS` 里随便起），拿它当判据会在
    「用户把 deepseek-flash 换个名字」时失效。域名是端点的固有属性。

    ## 允许环境变量强制覆盖

    `LLM_<ID>_MAX_TOKENS=1/0` 显式指定。上游哪天修好了这个参数，
    不用改代码，改 .env 即可。
    """
    prefix = "LLM_" + provider_id.upper().replace("-", "_")
    forced = _get(f"{prefix}_MAX_TOKENS").lower()
    if forced in ("1", "true", "yes"):
        return True
    if forced in ("0", "false", "no"):
        return False
    # 已知会 500 的端点：deepseek 官方域名 + 模型名带 deepseek
    host = base_url.lower()
    if "deepseek.com" in host:
        return False
    if "deepseek" in model.lower() and "ollama" not in host:
        return False
    return True


def list_providers() -> list[Provider]:
    """当前可用的 provider 列表，顺序即 `LLM_PROVIDERS` 里的顺序。

    **没有多 provider 配置时返回长度为 1 的列表**（由旧 `LLM_*` 合成），
    这样一个都不配也不会让前端以为「功能坏了」，只是没什么可切。
    """
    raw = _get("LLM_PROVIDERS")
    if raw:
        providers: list[Provider] = []
        for item in raw.split(","):
            provider_id = item.strip()
            if not provider_id:
                continue
            provider = _provider_from_env(provider_id)
            if provider is None:
                # 配了 id 但缺三件套：跳过并记一行，不整体报错。
                # 整体报错会导致「加了半个 provider 就把全站搞挂」。
                logger.warning("provider %s 配置不完整（缺 BASE_URL 或 MODEL），已跳过", provider_id)
                continue
            providers.append(provider)
        if providers:
            return providers

    legacy = _legacy_provider()
    return [legacy] if legacy else []


def get_provider(provider_id: str | None = None) -> Provider:
    """按 id 取 provider；不传则取第一个。

    取不到时抛 `LLMError(kind="not_configured")` —— 与原来 `llm_configured=False`
    的行为一致，调用方不用改错误处理。
    

    **读**：只取配置，不发起请求。
    """
    from app.services.llm import LLMError

    providers = list_providers()
    if not providers:
        raise LLMError(
            "未配置大模型：请在 .env 中设置 LLM_BASE_URL 与 LLM_MODEL"
            "（或配置 LLM_PROVIDERS 启用多模型）",
            kind="not_configured",
        )
    if provider_id is None:
        return providers[0]

    for provider in providers:
        if provider.id == provider_id:
            return provider
    # 给了不存在的 id：回退到第一个而不是报错。
    # 理由：这个 id 可能来自用户上一次的选择，而那个 provider 后来被删了。
    # 直接报错会让整个页面打不开，回退至少还能用。
    logger.warning("请求的 provider %s 不存在，回退到 %s", provider_id, providers[0].id)
    return providers[0]


def has_multiple() -> bool:
    """是否真的能切换（>1 个 provider）。前端据此决定要不要显示下拉。"""
    return len(list_providers()) > 1


def get_vision_provider(provider_id: str | None = None) -> Provider:
    """取一个**支持图片**的 provider。

    ## 为什么要单独一个入口

    多 provider 并存后，用户可能选了 `deepseek-v4-pro` 再上传图片 ——
    那个模型只支持 text，直接发图会拿到 400，报错信息还是上游的英文
    「invalid content type」，用户看不懂。

    这里的策略：**指定的 provider 不支持视觉就自动找一个支持的**，
    而不是报错。理由是「传了图片想看结果」这个意图很明确，
    换个模型能办到的事情不该让用户自己去改配置。

    一个都没有时才报错，并说明该怎么办。
    

    **读**：只取配置，不发起请求。
    """
    from app.services.llm import LLMError

    providers = list_providers()
    if not providers:
        raise LLMError(
            "未配置大模型：请设置 LLM_BASE_URL 与 LLM_MODEL，或配置 LLM_PROVIDERS",
            kind="not_configured",
        )

    if provider_id:
        for provider in providers:
            if provider.id == provider_id:
                if provider.supports_vision:
                    return provider
                # 指定的不支持视觉：往下找
                logger.warning(
                    "provider %s 不支持图片输入，改用支持视觉的 provider", provider.id
                )
                break

    for provider in providers:
        if provider.supports_vision:
            return provider

    raise LLMError(
        "当前没有支持图片输入的模型。图片理解需要多模态模型"
        "（如 deepseek-flash 或 qwen-vl 系列）；"
        "请在 .env 里配一个带 VISION 能力的 provider",
        kind="not_configured",
    )


# ---------------------------------------------------------------- 展示用模型名


def default_model_name() -> str | None:
    """不传 `provider_id` 时**实际会调用**的模型名；一个都没配时返回 `None`。

    ## 为什么需要它（2026-11-24）

    接口自述与记录快照原来直接读 `settings.LLM_MODEL` —— 那是**旧单模型配置**的值。
    一旦配了 `LLM_PROVIDERS`，它就和真实调用不一致：`.env` 里 `LLM_MODEL=deepseek-flash`，
    而 `get_provider(None)` 返回 `LLM_PROVIDERS` 的第一个（`qwen-cloud`），
    于是 `/vision/capabilities` 自述 `deepseek-flash`、真实答复却标 `qwen3.7-plus`。

    **只用于展示与快照，不参与调用决策** —— 决策在 `get_provider()`。
    用 `list_providers()` 而不是 `get_provider()`，避免「没配就抛异常」把
    一个纯展示接口打成 500。
    """
    providers = list_providers()
    return providers[0].model if providers else None


def vision_model_name() -> str | None:
    """识图**实际会调用**的模型名；没有支持视觉的 provider 时返回 `None`。

    挑选逻辑必须与 `get_vision_provider()` 完全一致（取列表里第一个
    `supports_vision`），否则又会造出「自述的模型 ≠ 真实答复的模型」。
    """
    for provider in list_providers():
        if provider.supports_vision:
            return provider.model
    return None


#: 测试与嵌入场景用的覆盖表。**生产代码不要写它**。
#:
#: 存在的理由：`llm.py` 里的 `get_settings` 被测试 monkeypatch 成桩对象，
#: 但那是**另一个模块的符号**，provider 层 import 的是自己那份，替换不到。
#: 于是桩配置传不进来，测试会真的打到外网（2026-11-15 实测 17 个用例因此失败）。
#:
#: 用显式覆盖表而不是再 monkeypatch 一次，是因为「让测试能注入配置」这件事
#: 应该在产品代码里有一等公民的位置，而不是靠层层 patch 猜哪个符号被谁 import 了。
_OVERRIDES: dict[str, str] = {}


def set_overrides(values: dict[str, str] | None) -> None:
    """设置覆盖值（仅供测试）。传 None 清空。"""
    _OVERRIDES.clear()
    if values:
        _OVERRIDES.update(values)


def _get_override(key: str) -> str | None:
    return _OVERRIDES.get(key)


def resolve_settings(settings) -> None:
    """把外部 Settings 对象上的 LLM_* 值灌进覆盖表。

    `llm.py` 在每次调用前用它把**当前**的 settings 交给 provider 层 ——
    这样测试把 `llm.get_settings` 换成桩对象时，桩里的 base_url / model
    能真正传到 provider 层，请求才会打到桩服务而不是外网。
    """
    values: dict[str, str] = {}
    for key in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        value = getattr(settings, key, None)
        if value is not None:
            values[key] = str(value)
    # 同时接受 provider 列表：桩对象若没设，就不写，保留文件里的
    providers = getattr(settings, "LLM_PROVIDERS", None)
    if providers is not None:
        values["LLM_PROVIDERS"] = str(providers)
    set_overrides(values)
