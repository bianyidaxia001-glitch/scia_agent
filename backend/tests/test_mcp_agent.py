"""外部工具 Agent（MCP）的单元测试。

**不启动真实 server**（npx 拉包慢且依赖网络），只测配置解析与安全边界：
写操作默认被拦、未配置时给出可操作的提示。真实连通性由手工联调覆盖
（`scripts/` 下没有对应脚本，联调记录见 `_工作区/_计划表_第三阶段_知识库与智能体.md`）。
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
