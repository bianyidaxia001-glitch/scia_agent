"""MCP 客户端（接入外部 MCP server，把它们的工具借给我们的智能体）。

## 方向（2026-11-20 需求方定的）

**接外面的进来**，不是把我们的能力暴露出去。所以这里的角色是 client：
连一个外部 server（本地 stdio 子进程），列出它有哪些工具，需要时调一个。
这些工具进「外部工具 Agent」，与内置的 13 个工具并列，不替换任何一个。

## 为什么自己读 .env 而不是用 Settings

`MCP_<ID>_*` 是**动态键**（每个用户配的 server 名都不一样），pydantic Settings 只认
预先声明过的字段，读不进来。和 `llm_providers._env_map()` 是同一个理由，
这里直接复用那个函数，避免两套读法在「空值算不算配置」上产生分歧。

## 为什么要开子进程而不是 HTTP

MCP 的 stdio 传输是**最不容易被环境坑**的一种：不占端口、不需要额外的服务常驻、
进程随调用起落。代价是每次调用要重新握手（一次 read/list 约 1–2 秒），
用来做「演示 + 少量工具调用」够用；高频场景应该换成常驻连接（本版不做）。

## 安全边界

- server 的启动命令来自 `.env`，**不来自用户输入**，避免把任意命令当配置执行；
- 调用参数只透传，不在服务端做二次解释；
- 默认不配任何 server，未配置时明确报「未配置」，不静默降级。
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from dataclasses import dataclass, field

from app.services.llm_providers import _env_map

logger = logging.getLogger(__name__)

#: 单次调用（握手 + 执行）的超时。npx 冷启动要拉包，首次可能更慢，给足 60 秒。
DEFAULT_TIMEOUT_SECONDS = 60.0


class McpError(RuntimeError):
    """MCP 相关失败（未配置 / server 起不来 / 调用超时）。"""


@dataclass(slots=True)
class McpServerConfig:
    """一个 MCP server 的启动配置。"""

    id: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    label: str = ""
    #: 调用时自动补的默认参数（`MCP_<ID>_DEFAULTS=path=C:/repo`）。
    #: 只补「调用方没给」的键 —— 显式传了就以调用方为准。
    defaults: dict[str, str] = field(default_factory=dict)


def _split_args(raw: str) -> list[str]:
    """参数用逗号分隔。

    为什么不支持带逗号的参数：路径里出现逗号是极少数，为它引入转义规则会让
    `.env` 更难维护。真遇到时改用 `MCP_<ID>_ARGS_FILE` 那种方案，别在这里加语法。
    """
    return [item.strip() for item in (raw or "").split(",") if item.strip()]


def _parse_env(raw: str) -> dict[str, str]:
    """`MCP_<ID>_ENV` 写成 `K=V;K2=V2`。

    用途举例：`npm_config_registry=https://registry.npmmirror.com` —— 不改全局 npm 配置，
    只给这个子进程生效。写错格式直接跳过该项，不阻断启动。
    """
    pairs: dict[str, str] = {}
    for chunk in (raw or "").split(";"):
        if "=" not in chunk:
            continue
        key, value = chunk.split("=", 1)
        if key.strip():
            pairs[key.strip()] = value.strip()
    return pairs


def load_servers() -> list[McpServerConfig]:
    """从 `.env` 读全部 server 配置；没配就返回空列表。"""
    env = _env_map()
    ids = [item.strip() for item in (env.get("MCP_SERVERS") or "").split(",") if item.strip()]

    servers: list[McpServerConfig] = []
    for server_id in ids:
        prefix = f"MCP_{server_id.upper().replace('-', '_')}"
        command = (env.get(f"{prefix}_COMMAND") or "").strip()
        if not command:
            logger.warning("MCP server %s 缺少 %s_COMMAND，已跳过", server_id, prefix)
            continue
        servers.append(
            McpServerConfig(
                id=server_id,
                command=command,
                args=_split_args(env.get(f"{prefix}_ARGS") or ""),
                env=_parse_env(env.get(f"{prefix}_ENV") or ""),
                cwd=(env.get(f"{prefix}_CWD") or "").strip() or None,
                label=(env.get(f"{prefix}_LABEL") or server_id).strip(),
                defaults=_parse_env(env.get(f"{prefix}_DEFAULTS") or ""),
            )
        )
    return servers


def get_server(server_id: str) -> McpServerConfig:
    """按 id 取 MCP 服务器配置（**读**：只取配置，不建立连接）。

    「取配置」与「建连接」分开，是为了让「列出可用工具」这件事不必真连上去。

    报错里带上已配置的 id 列表：`MCP_SERVERS` 是 `.env` 里的一行字符串，
    拼错一个字母时，只说「没有名为 x 的 server」等于让人回去翻配置。
    """
    for server in load_servers():
        if server.id == server_id:
            return server
    available = [server.id for server in load_servers()]
    if not available:
        raise McpError("未配置任何 MCP server（在 backend/.env 里设置 MCP_SERVERS 与 MCP_<ID>_COMMAND）")
    raise McpError(f"没有名为 {server_id} 的 MCP server；已配置：{available}")


def _readable_error(text: str) -> str:
    """从 server 的报错里抽出人能读的那一句。

    有些 server（如 @cyanheads/git-mcp-server）把错误当 Pino 结构化日志吐回来：
    一行几百字符的 JSON 里套着 errorStack、rootCause，直接显示到界面上没人看得懂。
    这里按行解析，取 `rootCause.message` / `error` / `msg`，找不到就原文截断。
    """
    fallback = text.strip()[:400]
    if not fallback.startswith("{"):
        return fallback
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        root = payload.get("errorData") or {}
        root_cause = root.get("rootCause") if isinstance(root, dict) else None
        for candidate in (
            root_cause.get("message") if isinstance(root_cause, dict) else None,
            root.get("originalMessage") if isinstance(root, dict) else None,
            payload.get("error") if isinstance(payload.get("error"), str) else None,
        ):
            if candidate:
                return str(candidate)[:400]
    return fallback


def _run_async(coro, *, timeout: float = DEFAULT_TIMEOUT_SECONDS):
    """在**独立线程**里跑一次异步流程。

    不能直接 `asyncio.run`：这个函数会被 FastAPI 的同步线程池调用，但同一个线程
    将来可能被别处复用；开线程跑能保证「没有正在运行的事件循环」这个前提永远成立。
    顺带把超时做在 `wait_for` 上，避免 npx 卡住时把整个请求拖死。
    """
    box: dict[str, object] = {}

    def runner() -> None:
        try:
            box["value"] = asyncio.run(asyncio.wait_for(coro, timeout=timeout))
        except BaseException as exc:  # noqa: BLE001 - 交回主线程重新抛
            box["error"] = exc

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join(timeout + 5)

    if thread.is_alive():
        raise McpError(f"MCP 调用超时（>{timeout:.0f}s），server 可能卡在启动阶段")
    if "error" in box:
        exc = box["error"]
        if isinstance(exc, McpError):
            raise exc
        # asyncio 的 TimeoutError 是空 message —— 直接包进 "MCP 调用失败：" 会得到
        # 一句没有主语的报错，现场根本不知道是超时还是配置错。
        if isinstance(exc, asyncio.TimeoutError):
            raise McpError(f"MCP 调用超时（>{timeout:.0f}s），server 可能卡在启动阶段")
        raise McpError(f"MCP 调用失败：{exc}") from exc  # type: ignore[arg-type]
    return box.get("value")


async def _with_session(server: McpServerConfig, action):
    """起子进程 → 握手 → 执行 action → 关闭。"""
    try:
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client
    except ImportError as exc:  # pragma: no cover - 依赖缺失时的明确提示
        raise McpError("未安装 mcp SDK：pip install mcp") from exc

    params = StdioServerParameters(
        command=server.command,
        args=server.args,
        env=server.env or None,
        cwd=server.cwd,
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            return await action(session)


def list_tools(server_id: str, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> list[dict]:
    """列出某个 server 暴露的工具（名称 / 说明 / 入参 schema）。"""
    server = get_server(server_id)

    async def action(session):
        result = await session.list_tools()
        return [
            {
                "name": tool.name,
                "description": (tool.description or "").strip(),
                # 入参 schema 的属性名随 SDK 版本变：老版本是 `inputSchema`（驼峰，
                # 协议里的写法），当前这版 SDK 落成 `input_schema`。只读驼峰会让
                # 列表里每个工具的 schema 都是空对象 —— 前端「参数」一栏永远空白，
                # 且不会报错（2026-11-22 接 git server 时才发现）。
                "schema": getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {},
            }
            for tool in result.tools
        ]

    return _run_async(_with_session(server, action), timeout=timeout)


def call_tool(
    server_id: str,
    tool_name: str,
    arguments: dict | None = None,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    """调用 server 上的一个工具，返回文本化结果。

    只抽文本内容：MCP 的返回可能是文本、图片、资源引用，业务侧现在只需要文本；
    其它类型保留类型名，避免静默丢弃（演示时能看出「这里本来有图」）。
    """
    server = get_server(server_id)

    async def action(session):
        # 默认参数垫底：git server 的每个工具都要 `path`，而它不认进程 cwd，
        # 只能在参数里给。让每次调用都手写绝对路径不现实，配置里给一次即可。
        merged = {**server.defaults, **(arguments or {})}
        result = await session.call_tool(tool_name, merged)
        texts: list[str] = []
        others: list[str] = []
        for item in getattr(result, "content", []) or []:
            text = getattr(item, "text", None)
            if text:
                texts.append(str(text))
            else:
                others.append(type(item).__name__)
        is_error = bool(getattr(result, "is_error", False) or getattr(result, "isError", False))
        joined = "\n".join(texts).strip()
        return {
            # 字段名随 SDK 版本变：老版 `isError`（协议写法），当前版落成 `is_error`。
            # 只读驼峰会让**所有工具错误都显示成成功**（2026-11-22 实测：git 工具
            # 报「No session working directory set」时 is_error 仍是 False）。
            "is_error": is_error,
            "text": _readable_error(joined) if is_error else joined,
            "non_text_blocks": others,
        }

    return _run_async(_with_session(server, action), timeout=timeout)
