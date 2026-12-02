"""外部工具 Agent（MCP）的单元测试。

**不启动真实 server**（npx 拉包慢且依赖网络），只测配置解析与安全边界：
写操作默认被拦、未配置时给出可操作的提示。真实连通性由手工联调覆盖
（`scripts/` 下没有对应脚本；联调记录随原计划表于 2026-12-02 清理，行为口径以本组用例为准）。
"""

from __future__ import annotations

import pytest

from app.services import mcp_client
from app.services.agents import registry, tools


def _fake_env(monkeypatch, mapping: dict[str, str]) -> None:
    monkeypatch.setattr(mcp_client, "_env_map", lambda: mapping)


def test_mcp_agent_is_registered():
    spec = registry.AGENT_MAP["mcp"]
    assert spec.name == "外部工具 Agent"
    assert spec.handler is tools.run_mcp


def test_load_servers_parses_args_and_env(monkeypatch):
    _fake_env(monkeypatch, {
        "MCP_SERVERS": "filesystem",
        "MCP_FILESYSTEM_COMMAND": "npx",
        "MCP_FILESYSTEM_ARGS": "-y,@modelcontextprotocol/server-filesystem,/tmp/docs",
        "MCP_FILESYSTEM_ENV": "npm_config_registry=https://registry.npmmirror.com",
        "MCP_FILESYSTEM_LABEL": "本地文件",
    })

    servers = mcp_client.load_servers()

    assert len(servers) == 1
    assert servers[0].command == "npx"
    assert servers[0].args[-1] == "/tmp/docs"
    assert servers[0].env["npm_config_registry"] == "https://registry.npmmirror.com"
    assert servers[0].label == "本地文件"


def test_missing_command_is_skipped(monkeypatch):
    _fake_env(monkeypatch, {"MCP_SERVERS": "broken"})

    assert mcp_client.load_servers() == []


def test_unknown_server_lists_available(monkeypatch):
    _fake_env(monkeypatch, {"MCP_SERVERS": "filesystem", "MCP_FILESYSTEM_COMMAND": "npx"})

    with pytest.raises(mcp_client.McpError) as exc:
        mcp_client.get_server("sqlite")

    assert "filesystem" in str(exc.value)


def test_no_server_configured_raises_with_hint(monkeypatch, db, make_user):
    _fake_env(monkeypatch, {})
    user = make_user()

    with pytest.raises(tools.AgentToolError) as exc:
        tools.run_mcp(db, actor=user, task="看看外部工具", params={}, context={})

    assert "MCP_SERVERS" in str(exc.value)


def test_write_tool_requires_explicit_flag(monkeypatch, db, make_user):
    _fake_env(monkeypatch, {"MCP_SERVERS": "filesystem", "MCP_FILESYSTEM_COMMAND": "npx"})
    user = make_user()

    with pytest.raises(tools.AgentToolError) as exc:
        tools.run_mcp(
            db,
            actor=user,
            task="改一下文件",
            params={"server": "filesystem", "tool": "write_file", "arguments": {}},
            context={},
        )

    assert "allow_write" in str(exc.value)


# ---------------------------------------------------------------- 第二个 server：git（S4-2）


def _git_env(monkeypatch, *, defaults: str = "path=C:/repo") -> None:
    _fake_env(monkeypatch, {
        "MCP_SERVERS": "filesystem,git",
        "MCP_FILESYSTEM_COMMAND": "npx",
        "MCP_FILESYSTEM_ARGS": "-y,@modelcontextprotocol/server-filesystem,/tmp/docs",
        "MCP_GIT_COMMAND": "npx",
        "MCP_GIT_ARGS": "-y,@cyanheads/git-mcp-server",
        "MCP_GIT_DEFAULTS": defaults,
        "MCP_GIT_LABEL": "本仓库 Git 历史",
    })


def test_two_servers_are_listed(monkeypatch):
    """多 server 时两个都要能选到 —— `.env` 里是 `MCP_SERVERS=a,b`。"""
    _git_env(monkeypatch)
    servers = {s.id: s for s in mcp_client.load_servers()}
    assert set(servers) == {"filesystem", "git"}
    assert servers["git"].label == "本仓库 Git 历史"
    assert servers["git"].defaults == {"path": "C:/repo"}


def test_git_read_tools_pass_without_allow_write(monkeypatch, db, make_user):
    """git 的纯读工具不该被写保护挡住（挡住的话「读仓库历史」这个诉求没法用）。"""
    _git_env(monkeypatch)
    monkeypatch.setattr(
        mcp_client,
        "call_tool",
        lambda server_id, tool, args=None, **kw: {"is_error": False, "text": "3 commits", "non_text_blocks": []},
    )
    user = make_user()

    result = tools.run_mcp(
        db,
        actor=user,
        task="看看最近改了什么",
        params={"server": "git", "tool": "git_log", "arguments": {"maxCount": 3}},
        context={},
    )
    assert result["text"] == "3 commits"
    assert result["server"] == "git"


def test_git_write_tools_still_require_flag(monkeypatch, db, make_user):
    """能读不等于能写：commit / push 这类仍然要 allow_write。"""
    _git_env(monkeypatch)
    user = make_user()

    with pytest.raises(tools.AgentToolError) as exc:
        tools.run_mcp(
            db,
            actor=user,
            task="提交一下",
            params={"server": "git", "tool": "git_commit", "arguments": {}},
            context={},
        )
    assert "allow_write" in str(exc.value)


def test_default_arguments_are_merged_under_explicit_ones(monkeypatch):
    """配置里的默认参数垫底，调用方显式给的优先。"""
    captured: dict = {}

    class _Session:
        async def call_tool(self, name, args):
            captured.update(args)
            return _FakeToolResult(ok=True)

    async def _fake_with_session(server, action):
        return await action(_Session())

    monkeypatch.setattr(mcp_client, "get_server", lambda sid: mcp_client.McpServerConfig(
        id="git", command="npx", defaults={"path": "C:/repo"}
    ))
    monkeypatch.setattr(mcp_client, "_with_session", _fake_with_session)

    mcp_client.call_tool("git", "git_log", {"maxCount": 3})
    assert captured == {"path": "C:/repo", "maxCount": 3}

    captured.clear()
    mcp_client.call_tool("git", "git_log", {"path": "D:/other"})
    assert captured == {"path": "D:/other"}


class _FakeToolResult:
    """最小可用的 CallToolResult 替身。字段名两个版本都要能认（见下面的用例）。"""

    def __init__(self, *, ok: bool, content: list | None = None, snake: bool = True) -> None:
        self.content = content or [_FakeText("ok")]
        if snake:
            self.is_error = not ok
        else:
            self.isError = not ok  # 老版 SDK

    def __getattr__(self, item):  # pragma: no cover - 只为了让缺失字段返回 False
        if item in {"is_error", "isError"}:
            return False
        raise AttributeError(item)


class _FakeText:
    def __init__(self, text: str) -> None:
        self.text = text


@pytest.mark.parametrize("snake", [True, False])
def test_tool_error_is_detected_on_both_field_names(monkeypatch, snake):
    """工具级失败必须识别出来。

    老代码只读 `isError`，而当前 SDK 落成 `is_error` —— 结果是**所有工具错误都被
    当成成功**（2026-11-22 实测：git 工具报错时 is_error 仍是 False）。
    """

    class _Session:
        async def call_tool(self, name, args):
            return _FakeToolResult(ok=False, content=[_FakeText("Error: boom")], snake=snake)

    async def _fake_with_session(server, action):
        return await action(_Session())

    monkeypatch.setattr(mcp_client, "get_server", lambda sid: mcp_client.McpServerConfig(id="git", command="npx"))
    monkeypatch.setattr(mcp_client, "_with_session", _fake_with_session)

    result = mcp_client.call_tool("git", "git_log", {})
    assert result["is_error"] is True
    assert "boom" in result["text"]


def test_connect_failure_falls_back_to_actionable_error(monkeypatch, db, make_user):
    """建连失败要有可操作的说明，而不是 500。

    用不存在的命令启动 server 是最常见的坏配置（命令名写错 / 没装 npx）。
    """

    class _BrokenSession:
        pass

    async def _explode(server, action):
        raise FileNotFoundError("no such command: npx-not-exist")

    monkeypatch.setattr(mcp_client, "get_server", lambda sid: mcp_client.McpServerConfig(
        id="broken", command="npx-not-exist"
    ))
    monkeypatch.setattr(mcp_client, "_with_session", _explode)

    with pytest.raises(mcp_client.McpError) as exc:
        mcp_client.call_tool("broken", "anything", {})
    assert "no such command" in str(exc.value)

    # 经 Agent 层调用时转成 AgentToolError（接口层会渲染成 4xx 说明，不是 500）
    monkeypatch.setattr(mcp_client, "load_servers", lambda: [
        mcp_client.McpServerConfig(id="broken", command="npx-not-exist")
    ])
    user = make_user()
    with pytest.raises(tools.AgentToolError) as err:
        tools.run_mcp(db, actor=user, task="跑一下", params={"server": "broken", "tool": "git_log"}, context={})
    assert "外部工具调用失败" in str(err.value)


def test_timeout_is_reported_as_mcp_error():
    """server 卡住时要报超时，不能把请求一直挂着。"""
    import asyncio

    async def _slow():
        await asyncio.sleep(5)

    with pytest.raises(mcp_client.McpError) as exc:
        mcp_client._run_async(_slow(), timeout=0.2)
    assert "超时" in str(exc.value)
