"""大模型客户端（OpenAI 兼容协议，本地 vLLM / Ollama 优先）。

行为约定（合规与诚实性要求）：
- 未配置 `LLM_BASE_URL` / `LLM_MODEL` 时抛 `LLMError(kind="not_configured")`，
  **绝不用规则拼凑内容冒充模型输出**；
- 只走 HTTP，可注入 `httpx.Client`（便于用 MockTransport 做集成测试）；
- 响应必须是 JSON；解析失败归为 `invalid_response`，由调用方明确提示而不是兜底编造；
- 支持 `chat_json`（一次性返回解析后的 JSON）与 `chat_stream`（流式返回原始增量文本），
  后者用于前端「先显示回答、边生成边出现」的体验。
"""

import json
import logging
import re
import time
from collections.abc import Iterator
from typing import Any

import httpx

from app.core.config import get_settings
from app.services.llm_providers import (
    get_provider,
    get_vision_provider,
    resolve_settings,
)

logger = logging.getLogger(__name__)

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)
# 用于从（可能尚未闭合的）JSON 文本中定位 answer 字段的值
_ANSWER_KEY_RE = re.compile(r'"answer"\s*:\s*"')


# 重试策略：只对「瞬时故障」重试一次。
#
# 为什么只重试 1 次：这是在线交互链路，用户盯着屏幕等首字。重试 2 次意味着最坏情况
# 等待时间翻三倍，比一次明确的失败更糟。宁可让用户看到"本次失败，可重试"。
#
# 哪些重试：连接/超时类 httpx 错误、HTTP 5xx、HTTP 429（限流，通常几秒后可用）。
# 哪些不重试：其余 4xx —— 参数错、鉴权错、模型不存在，重试只会得到同样结果。
_MAX_ATTEMPTS = 2
_BACKOFF_SECONDS = (0.0, 1.5)


def _should_retry_status(status: int) -> bool:
    """5xx 与 429 是服务端瞬时状态，值得重试；其余 4xx 是请求本身有问题。"""
    return status >= 500 or status == 429


def _sleep_before_retry(attempt: int) -> None:
    delay = _BACKOFF_SECONDS[min(attempt, len(_BACKOFF_SECONDS) - 1)]
    if delay > 0:
        time.sleep(delay)


class LLMError(RuntimeError):
    """大模型调用失败。

    kind：not_configured（未配置模型）、network（网络/上游异常）、invalid_response（响应无法解析）。
    """

    def __init__(self, message: str, kind: str = "network") -> None:
        super().__init__(message)
        self.kind = kind


def parse_json_content(content: str) -> dict[str, Any]:
    """从模型输出中解析 JSON（容忍 ```json 围栏与前后多余文本）。"""
    cleaned = _CODE_FENCE_RE.sub("", content or "").strip()
    if not cleaned:
        raise LLMError("模型返回内容为空", kind="invalid_response")

    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start < 0 or end <= start:
            raise LLMError("模型返回内容不是合法 JSON", kind="invalid_response") from None
        try:
            payload = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LLMError(f"模型返回内容无法解析为 JSON：{exc}", kind="invalid_response") from exc

    if not isinstance(payload, dict):
        raise LLMError("模型返回的 JSON 不是对象", kind="invalid_response")
    return payload


def chat_json(
    *,
    system: str,
    user: str,
    client: httpx.Client | None = None,
    temperature: float = 0.2,
    max_tokens: int = 3000,
    provider_id: str | None = None,
    timeout: float | None = None,
    max_attempts: int | None = None,
) -> tuple[dict[str, Any], str]:
    """调用 OpenAI 兼容的 /chat/completions，返回 (解析后的 JSON, 实际使用的模型名)。

    `provider_id` 不传时用第一个可用 provider —— 与改造前「只有一组 LLM_* 配置」
    的行为完全一致，所以既有调用点不用改。

    ## timeout / max_attempts：给"延迟敏感"的调用点用的（2026-11-27）

    默认值取自 `LLM_TIMEOUT_SECONDS`（90 秒）+ `_MAX_ATTEMPTS`（2 次）——
    那是为**生成任务**设的：写一整章正文等两分钟是合理的。

    但有些调用点只等一个短结果，比如**查询改写**（把中文问题转成英文关键词）。
    那种场景沿用 90 秒会出问题：模型不可用时用户点一下搜索要卡 90 秒，
    再叠加一次重试退避就是 90+1.5+90 ≈ 3 分钟。**用户早就关页面了。**

    所以延迟敏感的调用点显式传小值（改写用 5 秒 + 不重试）：
    改写失败有词表兜底，重试的收益远小于让用户干等。
    """
    settings = get_settings()
    # 把自己这份 settings 交给 provider 层：测试会把 `get_settings` 换成桩对象，
    # 而 provider 层 import 的是它自己那份符号，替换不到 —— 显式传过去才生效。
    resolve_settings(settings)
    provider = get_provider(provider_id)

    url = provider.chat_url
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
        "response_format": {"type": "json_object"},
    }
    # 千问云端默认开思考模式，会先吐一大段 reasoning_content 再给答案。
    # 实测「生成讲解稿」7—9 秒 → 47 秒、同题 token 121 → 325。
    # 关掉之后 reasoning 归零，而正文反而更长（不浪费在推理上）。
    # 只有百炼域名才带这个字段（见 Provider.disable_thinking）。
    if provider.disable_thinking:
        body["enable_thinking"] = False
    # max_tokens 按**端点能力**决定发不发（见 Provider.supports_max_tokens）：
    # DeepSeek V4.1-Flash 的兼容端点对任何 max_tokens 值都回 500，
    # 而百炼千问 / Ollama 正常接受。早先一律不发，等于把「输出偏少」
    # 锁死在模型默认值上 —— 11.13 需求方说的「出来东西很少」有这一份原因。
    if provider.supports_max_tokens:
        body["max_tokens"] = max_tokens

    owns_client = client is None
    effective_timeout = timeout if timeout is not None else settings.LLM_TIMEOUT_SECONDS
    attempts = max_attempts if max_attempts is not None else _MAX_ATTEMPTS
    http = client or httpx.Client(timeout=effective_timeout)
    response: httpx.Response | None = None
    try:
        for attempt in range(attempts):
            try:
                response = http.post(url, headers=headers, json=body)
            except httpx.HTTPError as exc:
                if attempt + 1 < attempts:
                    logger.warning("大模型请求失败，准备重试（%s/%s）：%s", attempt + 1, attempts - 1, exc)
                    _sleep_before_retry(attempt)
                    continue
                raise LLMError(f"调用大模型失败：{exc}", kind="network") from exc

            if _should_retry_status(response.status_code) and attempt + 1 < attempts:
                logger.warning(
                    "大模型返回 %s，准备重试（%s/%s）",
                    response.status_code,
                    attempt + 1,
                    attempts - 1,
                )
                _sleep_before_retry(attempt)
                continue
            break
    finally:
        if owns_client:
            http.close()

    if response is None:  # pragma: no cover - 循环必然赋值或抛错
        raise LLMError("调用大模型失败：未取得响应", kind="network")

    if response.status_code >= 400:
        detail = response.text[:300]
        raise LLMError(
            f"大模型返回错误状态 {response.status_code}：{detail}",
            kind="network" if response.status_code >= 500 else "invalid_response",
        )

    try:
        payload = response.json()
        content = payload["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("大模型响应结构不符合 OpenAI 兼容格式", kind="invalid_response") from exc

    model_name = str(payload.get("model") or provider.model)
    return parse_json_content(content), model_name


async def chat_vision(
    *,
    system: str,
    prompt: str,
    image_b64: str,
    image_mime: str = "image/png",
    client: httpx.Client | None = None,
    temperature: float = 0.2,
    timeout: float = 120.0,
    provider_id: str | None = None,
) -> tuple[str, str]:
    """调用多模态接口：图片 + 文字 → 文字答复。

    ## 与 chat_json 的差别

    - `user` 的内容从字符串换成 content 数组（OpenAI 兼容的多模态格式）
    - **不强制 response_format=json_object**：让模型自由发挥更像在「看图说话」，
      强行 JSON 会让它把观察压成字段，反而不如自然语言有用
    - 返回纯文本而不是 dict

    ## 实测依据（2026-11-15）

    `deepseek-flash` 的 `input_modalities` 含 `image`，实测发一张带随机 6 位数字的图，
    模型准确读出 894882（猜中概率 1/900000），确认是真读图不是猜。
    注意：同端点的 `deepseek-v4-pro` 只支持 text，换模型前要先查 modalities。

    Args:
        system: 系统提示词，用于约束角色与输出风格
        prompt: 用户问题
        image_b64: 图片的 base64（不含 data: 前缀）
        image_mime: MIME 类型，默认 image/png
    """
    resolve_settings(get_settings())
    provider = get_vision_provider(provider_id)

    url = provider.chat_url
    headers = {"Content-Type": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"

    body: dict[str, Any] = {
        "model": provider.model,
        "messages": [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{image_mime};base64,{image_b64}"},
                    },
                ],
            },
        ],
        "temperature": temperature,
    }
    # 识图也关思考：读论文插图是「看一眼说结论」，不需要长篇推理。
    # 注意它和文本任务共用同一个 provider，判据也同一套。
    if provider.disable_thinking:
        body["enable_thinking"] = False

    owns_client = client is None
    http = client or httpx.Client(timeout=timeout)
    response: httpx.Response | None = None
    try:
        for attempt in range(_MAX_ATTEMPTS):
            try:
                response = http.post(url, headers=headers, json=body)
            except httpx.HTTPError as exc:
                if attempt + 1 < _MAX_ATTEMPTS:
                    logger.warning("多模态请求失败，准备重试（%s/%s）：%s", attempt + 1, _MAX_ATTEMPTS - 1, exc)
                    _sleep_before_retry(attempt)
                    continue
                raise LLMError(f"调用多模态模型失败：{exc}", kind="network") from exc

            if _should_retry_status(response.status_code) and attempt + 1 < _MAX_ATTEMPTS:
                logger.warning("多模态返回 %s，准备重试", response.status_code)
                _sleep_before_retry(attempt)
                continue
            break
    finally:
        if owns_client:
            http.close()

    if response is None:  # pragma: no cover
        raise LLMError("调用多模态模型失败：未取得响应", kind="network")

    if response.status_code >= 400:
        detail = response.text[:300]
        raise LLMError(
            f"多模态模型返回错误状态 {response.status_code}：{detail}",
            kind="network" if response.status_code >= 500 else "invalid_response",
        )

    try:
        payload = response.json()
        content = payload["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("多模态响应结构不符合 OpenAI 兼容格式", kind="invalid_response") from exc

    model_name = str(payload.get("model") or provider.model)
    return str(content or "").strip(), model_name


_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
}


def extract_partial_answer(buffer: str) -> str:
    """从（可能尚未闭合的）JSON 文本中提取 `answer` 字段的当前值。

    流式场景下模型输出的是 JSON 片段，逐字判断需要能容忍「转义符/\\uXXXX 只到一半」，
    因此这里做的是容错扫描：遇到未完成的转义或未闭合的引号即返回已解析部分。
    """
    match = _ANSWER_KEY_RE.search(buffer)
    if match is None:
        return ""

    out: list[str] = []
    index = match.end()
    while index < len(buffer):
        char = buffer[index]
        if char == "\\":
            if index + 1 >= len(buffer):
                break  # 转义序列还没接收完整
            nxt = buffer[index + 1]
            if nxt == "u":
                if index + 6 > len(buffer):
                    break
                try:
                    out.append(chr(int(buffer[index + 2 : index + 6], 16)))
                except ValueError:
                    pass
                index += 6
                continue
            out.append(_ESCAPES.get(nxt, nxt))
            index += 2
            continue
        if char == '"':
            break  # 值已闭合
        out.append(char)
        index += 1
    return "".join(out)


def chat_stream(
    *,
    system: str,
    user: str,
    client: httpx.Client | None = None,
    temperature: float = 0.2,
    max_tokens: int = 3000,
    provider_id: str | None = None,
) -> Iterator[str]:
    """流式调用 /chat/completions，逐段产出模型输出的**原始文本增量**。

    与 `chat_json` 的差异：不做 JSON 解析，调用方（问答服务）负责从增量里提取可展示的正文；
    这样既能保持「一次调用产出结构化字段」的既有设计，又能让前端边生成边显示。
    """
    settings = get_settings()
    # 把自己这份 settings 交给 provider 层：测试会把 `get_settings` 换成桩对象，
    # 而 provider 层 import 的是它自己那份符号，替换不到 —— 显式传过去才生效。
    resolve_settings(settings)
    provider = get_provider(provider_id)

    url = provider.chat_url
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
        "response_format": {"type": "json_object"},
        "stream": True,
    }
    # 同 chat_json：流式也要关思考，否则前端会先收到一大段推理增量。
    if provider.disable_thinking:
        body["enable_thinking"] = False
    # 同 chat_json：按端点能力决定发不发 max_tokens。
    if provider.supports_max_tokens:
        body["max_tokens"] = max_tokens

    owns_client = client is None
    http = client or httpx.Client(timeout=settings.LLM_TIMEOUT_SECONDS)
    # 流式重试的硬边界：只重试「还没吐出任何正文」的失败。
    # 一旦 yield 过增量，重试会让前端收到重复内容（而且无法撤回），
    # 因此 started=True 之后的任何异常都直接冒泡，不做重试。
    started = False
    try:
        for attempt in range(_MAX_ATTEMPTS):
            try:
                with http.stream("POST", url, headers=headers, json=body) as response:
                    if response.status_code >= 400:
                        response.read()
                        detail = response.text[:300]
                        retryable = _should_retry_status(response.status_code)
                        if retryable and attempt + 1 < _MAX_ATTEMPTS:
                            logger.warning(
                                "大模型流式返回 %s，准备重试（%s/%s）",
                                response.status_code,
                                attempt + 1,
                                _MAX_ATTEMPTS - 1,
                            )
                        else:
                            raise LLMError(
                                f"大模型返回错误状态 {response.status_code}：{detail}",
                                kind="network"
                                if response.status_code >= 500
                                else "invalid_response",
                            )
                    else:
                        # 手动迭代而非 yield from：必须在每次产出前把 started 置位，
                        # 否则「已吐出内容后连接中断」会被当成可重试，导致正文重复。
                        for chunk in _iter_stream_lines(response):
                            started = True
                            yield chunk
                        return
            except httpx.HTTPError as exc:
                if started or attempt + 1 >= _MAX_ATTEMPTS:
                    raise LLMError(f"调用大模型失败：{exc}", kind="network") from exc
                logger.warning(
                    "大模型流式请求失败，准备重试（%s/%s）：%s",
                    attempt + 1,
                    _MAX_ATTEMPTS - 1,
                    exc,
                )
            _sleep_before_retry(attempt)
    finally:
        if owns_client:
            http.close()


def _iter_stream_lines(response: httpx.Response) -> Iterator[str]:
    """把 SSE 行解析成正文增量。

    抽成独立生成器，是为了让 chat_stream 的重试循环结构清晰：
    重试只发生在「打开连接」阶段，解析与产出不参与重试判断。
    """
    for raw in response.iter_lines():
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        line = line.strip()
        if not line or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            continue
        choices = payload.get("choices") or []
        if not choices:
            continue
        delta = choices[0].get("delta") or {}
        text = delta.get("content")
        if text:
            yield str(text)
