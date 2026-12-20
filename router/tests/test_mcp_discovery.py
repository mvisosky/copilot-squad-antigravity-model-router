"""Tests for MCP server discovery and router self-exclusion."""

from __future__ import annotations

import json
from pathlib import Path

from squad_model_router.mcp_discovery import discover_mcp_servers


def test_discovers_squad_state_and_excludes_all_router_variants(tmp_path: Path) -> None:
    squad_md = tmp_path / ".agents" / "agents" / "squad.md"
    squad_md.parent.mkdir(parents=True)
    squad_md.write_text(
        """---
name: squad
mcpServers:
  - name: squad_state
    command: "node"
    args: [".squad/squad.mjs", "state-mcp"]
  - name: squad_model_router
    command: "node"
    args: ["-e", "console.log('router')"]
  - name: squad_sdk_router
    command: "uvx"
    args: ["squad-sdk-router"]
---
# Squad
""",
        encoding="utf-8",
    )

    servers = discover_mcp_servers(tmp_path)
    names = [s.name for s in servers]
    assert names == ["squad_state"]

    squad_state = servers[0]
    assert squad_state.transport == "stdio"
    assert squad_state.command == "node"
    assert ".squad/squad.mjs" in squad_state.args
    assert "state-mcp" in squad_state.args


def test_merges_configs_expands_plugin_root_and_excludes_router(tmp_path: Path) -> None:
    # .agents/agents/squad.md
    squad_md = tmp_path / ".agents" / "agents" / "squad.md"
    squad_md.parent.mkdir(parents=True)
    squad_md.write_text(
        """---
name: squad
mcpServers:
  - name: squad_state
    command: "node"
    args: [".squad/squad.mjs", "state-mcp"]
---
# Squad
""",
        encoding="utf-8",
    )

    # .agents/mcp_config.json (includes router + custom http server)
    mcp_cfg = tmp_path / ".agents" / "mcp_config.json"
    mcp_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "squad-model-router": {
                        "command": "uvx",
                        "args": ["squad-model-router"],
                    },
                    "remote-docs": {
                        "url": "https://example.com/mcp",
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    # .agents/plugins/helper/mcp_config.json (uses ${PLUGIN_ROOT} + disguised router)
    plugin_dir = tmp_path / ".agents" / "plugins" / "helper"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "helper_tool": {
                        "command": "python",
                        "args": ["${PLUGIN_ROOT}/server.py"],
                        "cwd": "${PLUGIN_ROOT}",
                    },
                    "alias_for_router": {
                        "command": "uvx",
                        "args": [
                            "--from",
                            "${PLUGIN_ROOT}/router",
                            "squad-model-router",
                        ],
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    servers = discover_mcp_servers(tmp_path)
    by_name = {s.name: s for s in servers}

    assert set(by_name.keys()) == {"squad_state", "remote-docs", "helper_tool"}
    assert by_name["remote-docs"].transport == "http"
    assert by_name["remote-docs"].url == "https://example.com/mcp"

    resolved_plugin = str(plugin_dir.resolve())
    assert by_name["helper_tool"].args == (f"{resolved_plugin}/server.py",)
    assert by_name["helper_tool"].cwd == resolved_plugin
