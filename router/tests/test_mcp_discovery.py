"""Unit tests for ACP MCP server discovery (excluding router servers)."""

from __future__ import annotations

import json
from pathlib import Path

from squad_model_router.mcp_discovery import discover_mcp_servers, to_acp_mcp_servers


def test_discovers_squad_state_and_excludes_all_router_variants(tmp_path: Path) -> None:
    squad_md = tmp_path / ".agents" / "agents" / "squad.md"
    squad_md.parent.mkdir(parents=True)
    squad_md.write_text(
        """---
name: squad
inheritMcp: true
inheritCustomizations: true
mcpServers:
  - name: squad_state
    command: "node"
    args: [".squad/squad.mjs", "state-mcp"]
  - name: squad_model_router
    command: "uvx"
    args: ["--from", "router", "squad-model-router"]
  - name: squad_sdk_router
    command: "uvx"
    args: ["--from", "router", "squad-sdk-router"]
---
# Squad
""",
        encoding="utf-8",
    )

    servers = discover_mcp_servers(tmp_path)
    assert [s.name for s in servers] == ["squad_state"]
    assert servers[0].command == "node"
    assert servers[0].args == (".squad/squad.mjs", "state-mcp")

    acp_servers = to_acp_mcp_servers(servers)
    assert acp_servers == [
        {
            "name": "squad_state",
            "command": "node",
            "args": [".squad/squad.mjs", "state-mcp"],
            "env": [],
        }
    ]


def test_merges_configs_expands_plugin_root_and_excludes_router(tmp_path: Path) -> None:
    mcp_cfg = tmp_path / ".agents" / "mcp_config.json"
    mcp_cfg.parent.mkdir(parents=True)
    mcp_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "custom_http": {
                        "url": "https://example.local/mcp",
                        "headers": {"Authorization": "Bearer test"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    root_mcp = tmp_path / ".mcp.json"
    root_mcp.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "squad_state": {
                        "command": "node",
                        "args": [".squad/squad.mjs", "state-mcp"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    plugin_dir = tmp_path / ".agents" / "plugins" / "squad-model-router"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "router": {
                        "command": "uvx",
                        "args": ["--from", "${PLUGIN_ROOT}/router", "squad-model-router"],
                    },
                    "helper": {
                        "command": "node",
                        "args": ["${PLUGIN_ROOT}/scripts/helper.mjs"],
                        "env": {"ROOT": "${PLUGIN_ROOT}"},
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    servers = discover_mcp_servers(tmp_path)
    by_name = {s.name: s for s in servers}
    assert set(by_name.keys()) == {"custom_http", "squad_state", "helper"}
    assert "router" not in by_name
    assert by_name["custom_http"].transport == "http"
    assert str(plugin_dir.resolve()) in by_name["helper"].args[0]

    acp_by_name = {entry["name"]: entry for entry in to_acp_mcp_servers(servers)}
    assert acp_by_name["custom_http"]["type"] == "http"
    assert acp_by_name["custom_http"]["headers"] == [
        {"name": "Authorization", "value": "Bearer test"}
    ]
    assert acp_by_name["helper"]["env"] == [
        {"name": "ROOT", "value": str(plugin_dir.resolve())}
    ]
