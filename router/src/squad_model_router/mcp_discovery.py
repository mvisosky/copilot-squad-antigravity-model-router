"""MCP server discovery for ACP worker sessions (excluding router servers)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROUTER_IDENTIFIER_RE = re.compile(
    r"squad[-_](sdk|model|antigravity[-_]model)[-_]router", re.IGNORECASE
)
FRONTMATTER_RE = re.compile(r"^---\r?\n([\s\S]*?)\r?\n---")


@dataclass(frozen=True)
class McpServerSpec:
    """Normalized MCP server specification discovered from workspace configs."""

    name: str
    transport: str  # "stdio" or "http"
    command: str | None = None
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)


def _is_router_server(name: str, spec: dict[str, Any]) -> bool:
    if ROUTER_IDENTIFIER_RE.search(name):
        return True
    command = str(spec.get("command", ""))
    if ROUTER_IDENTIFIER_RE.search(command):
        return True
    args = spec.get("args", [])
    if isinstance(args, list) and any(ROUTER_IDENTIFIER_RE.search(str(a)) for a in args):
        return True
    return False


def _expand_plugin_root(value: str, plugin_root: Path | None) -> str:
    if plugin_root is None:
        return value
    return value.replace("${PLUGIN_ROOT}", str(plugin_root))


def _spec_from_mapping(
    name: str,
    raw: dict[str, Any],
    plugin_root: Path | None = None,
) -> McpServerSpec | None:
    if _is_router_server(name, raw):
        return None

    url = raw.get("url") or raw.get("serverUrl")
    if isinstance(url, str) and url.strip():
        headers = {
            str(k): _expand_plugin_root(str(v), plugin_root)
            for k, v in (raw.get("headers") or {}).items()
            if isinstance(raw.get("headers"), dict)
        }
        return McpServerSpec(
            name=name,
            transport="http",
            url=_expand_plugin_root(url.strip(), plugin_root),
            headers=headers,
        )

    command = raw.get("command")
    if not isinstance(command, str) or not command.strip():
        return None

    raw_args = raw.get("args", [])
    args = tuple(
        _expand_plugin_root(str(a), plugin_root)
        for a in (raw_args if isinstance(raw_args, list) else [])
    )
    env = {
        str(k): _expand_plugin_root(str(v), plugin_root)
        for k, v in (raw.get("env") or {}).items()
        if isinstance(raw.get("env"), dict)
    }
    cwd_raw = raw.get("cwd")
    cwd = (
        _expand_plugin_root(str(cwd_raw), plugin_root)
        if isinstance(cwd_raw, str) and cwd_raw.strip()
        else None
    )

    return McpServerSpec(
        name=name,
        transport="stdio",
        command=_expand_plugin_root(command.strip(), plugin_root),
        args=args,
        env=env,
        cwd=cwd,
    )


def _load_from_squad_md(repo_root: Path) -> list[McpServerSpec]:
    squad_md = repo_root / ".agents" / "agents" / "squad.md"
    if not squad_md.is_file():
        return []
    match = FRONTMATTER_RE.match(squad_md.read_text(encoding="utf-8"))
    if not match:
        return []
    frontmatter = yaml.safe_load(match.group(1))
    if not isinstance(frontmatter, dict):
        return []

    raw_servers = frontmatter.get("mcpServers")
    specs: list[McpServerSpec] = []
    if isinstance(raw_servers, list):
        for item in raw_servers:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            spec = _spec_from_mapping(str(item["name"]), item)
            if spec:
                specs.append(spec)
    elif isinstance(raw_servers, dict):
        for name, item in raw_servers.items():
            if isinstance(item, dict):
                spec = _spec_from_mapping(str(name), item)
                if spec:
                    specs.append(spec)
    return specs


def _load_from_mcp_config(
    config_path: Path,
    plugin_root: Path | None = None,
) -> list[McpServerSpec]:
    if not config_path.is_file():
        return []
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    raw_servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(raw_servers, dict):
        return []

    specs: list[McpServerSpec] = []
    for name, item in raw_servers.items():
        if isinstance(item, dict):
            spec = _spec_from_mapping(str(name), item, plugin_root=plugin_root)
            if spec:
                specs.append(spec)
    return specs


def discover_mcp_servers(repo_root: Path) -> list[McpServerSpec]:
    """Discover MCP servers for ACP ``session/new``, excluding router servers.

    Precedence (first definition wins):
      1. ``.agents/agents/squad.md`` YAML frontmatter ``mcpServers``
      2. ``.agents/mcp_config.json``
      3. ``.mcp.json``
      4. ``.agents/plugins/*/mcp_config.json`` (with ``${PLUGIN_ROOT}`` expanded)
    """
    discovered: dict[str, McpServerSpec] = {}

    def _register(spec: McpServerSpec) -> None:
        if spec.name not in discovered:
            discovered[spec.name] = spec

    for spec in _load_from_squad_md(repo_root):
        _register(spec)

    for spec in _load_from_mcp_config(repo_root / ".agents" / "mcp_config.json"):
        _register(spec)

    for spec in _load_from_mcp_config(repo_root / ".mcp.json"):
        _register(spec)

    plugins_dir = repo_root / ".agents" / "plugins"
    if plugins_dir.is_dir():
        for plugin_dir in sorted(p for p in plugins_dir.iterdir() if p.is_dir()):
            mcp_file = plugin_dir / "mcp_config.json"
            for spec in _load_from_mcp_config(mcp_file, plugin_root=plugin_dir.resolve()):
                _register(spec)

    return list(discovered.values())


def to_acp_mcp_servers(specs: list[McpServerSpec]) -> list[dict[str, Any]]:
    """Convert normalized MCP specs into ACP ``session/new`` ``mcpServers`` entries."""
    result: list[dict[str, Any]] = []
    for spec in specs:
        if spec.transport == "stdio" and spec.command:
            result.append(
                {
                    "name": spec.name,
                    "command": spec.command,
                    "args": list(spec.args),
                    "env": [{"name": k, "value": v} for k, v in spec.env.items()],
                }
            )
        elif spec.transport == "http" and spec.url:
            result.append(
                {
                    "type": "http",
                    "name": spec.name,
                    "url": spec.url,
                    "headers": [{"name": k, "value": v} for k, v in spec.headers.items()],
                }
            )
    return result
