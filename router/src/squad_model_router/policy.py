"""Deterministic ACP `session/request_permission` policy engine for Squad specialists."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from squad_model_router.mcp_discovery import ROUTER_IDENTIFIER_RE

ALLOWED_PERMISSION_MODES: frozenset[str] = frozenset({"policy", "read_only", "allow_all"})

DEFAULT_PROTECTED_PATH_PATTERNS: tuple[str, ...] = (
    ".squad/casting/**",
    "**/.env",
    "**/.env.*",
    "**/.ssh/**",
    "**/.gemini/**",
    "**/.git-credentials",
    "**/.aws/**",
    "**/.kube/**",
)

DEFAULT_DENIED_COMMAND_PATTERNS: tuple[str, ...] = (
    r"\b(curl|wget|nc|ncat|netcat|socat|telnet|ftp|scp|sftp|rsync)\b",
    r"\b(Invoke-WebRequest|Invoke-RestMethod|iwr|irm)\b",
    r"\b(printenv|export\s+-p|Get-ChildItem\s+Env:)\b",
    r"(?:^|[\s;|&(])env(?:$|[\s;|&)])",
    r"\.env\b|\.ssh\b|\.gemini\b|\.git-credentials\b",
)

_READ_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "read_file",
        "view_file",
        "list_dir",
        "grep_search",
        "find_by_name",
        "view_file_outline",
        "view_code_item",
        "read_resource",
        "list_resources",
    }
)

_WRITE_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "write_file",
        "write_to_file",
        "edit_file",
        "replace_file_content",
        "multi_replace_file_content",
    }
)

_SHELL_TOOL_NAMES: frozenset[str] = frozenset(
    {"run_command", "bash", "Bash", "shell", "terminal"}
)

_RECURSION_TOOL_NAMES: frozenset[str] = frozenset(
    {"run_squad_agent", "wait_squad_agent", "cancel_squad_agent", "invoke_subagent"}
)

_READ_PATH_KEYS: tuple[str, ...] = (
    "Path",
    "AbsolutePath",
    "TargetFile",
    "SearchPath",
    "DirectoryPath",
    "path",
)

_WRITE_PATH_KEYS: tuple[str, ...] = (
    "Path",
    "TargetFile",
    "AbsolutePath",
    "path",
)

_SEGMENT_SPLIT_RE = re.compile(r"(?:&&|\|\||[;|\r\n])")


@dataclass(frozen=True)
class PermissionPolicy:
    """Resolved permission policy for a single Squad specialist ACP session."""

    mode: str = "policy"
    allow_bypass_sandbox: bool = False
    allow_shell: bool = True
    allow_writes: bool = True
    allow_outside_workspace_writes: bool = False
    protected_path_patterns: tuple[str, ...] = DEFAULT_PROTECTED_PATH_PATTERNS
    denied_command_patterns: tuple[str, ...] = DEFAULT_DENIED_COMMAND_PATTERNS
    allowed_command_prefixes: tuple[str, ...] = ()
    allowed_write_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class PolicyDecision:
    """Allow/deny verdict returned by the policy engine."""

    allow: bool
    reason: str


def _as_str_tuple(raw: Any, default: tuple[str, ...]) -> tuple[str, ...]:
    if raw is None:
        return default
    if not isinstance(raw, list):
        raise ValueError(f"Expected a JSON list of strings in permissions config, got {type(raw).__name__}.")
    return tuple(str(item) for item in raw)


def resolve_permission_policy(
    config: dict[str, Any],
    member_entry: dict[str, Any] | None = None,
) -> PermissionPolicy:
    """Merge top-level ``permissions`` with optional per-member ``permissions``."""
    base_raw = config.get("permissions")
    if base_raw is None:
        base: dict[str, Any] = {}
    elif isinstance(base_raw, dict):
        base = base_raw
    else:
        raise ValueError("Top-level 'permissions' must be a JSON object.")

    override_raw = member_entry.get("permissions") if isinstance(member_entry, dict) else None
    if override_raw is None:
        override: dict[str, Any] = {}
    elif isinstance(override_raw, dict):
        override = override_raw
    else:
        raise ValueError("Member 'permissions' must be a JSON object.")

    merged: dict[str, Any] = {**base, **override}

    mode = str(merged.get("mode", "policy")).strip().lower()
    if mode not in ALLOWED_PERMISSION_MODES:
        raise ValueError(
            f"Invalid permissions.mode '{mode}'. "
            f"Allowed values: {', '.join(sorted(ALLOWED_PERMISSION_MODES))}."
        )

    denied_patterns = _as_str_tuple(
        merged.get("denied_command_patterns"), DEFAULT_DENIED_COMMAND_PATTERNS
    )
    for pattern in denied_patterns:
        try:
            re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(
                f"Invalid regex in permissions.denied_command_patterns ({pattern!r}): {exc}"
            ) from exc

    return PermissionPolicy(
        mode=mode,
        allow_bypass_sandbox=bool(merged.get("allow_bypass_sandbox", False)),
        allow_shell=bool(merged.get("allow_shell", True)),
        allow_writes=bool(merged.get("allow_writes", True)),
        allow_outside_workspace_writes=bool(
            merged.get("allow_outside_workspace_writes", False)
        ),
        protected_path_patterns=_as_str_tuple(
            merged.get("protected_path_patterns"), DEFAULT_PROTECTED_PATH_PATTERNS
        ),
        denied_command_patterns=denied_patterns,
        allowed_command_prefixes=_as_str_tuple(
            merged.get("allowed_command_prefixes"), ()
        ),
        allowed_write_paths=_as_str_tuple(merged.get("allowed_write_paths"), ()),
    )


def _normalize_posix(value: str) -> str:
    """Normalize a path string to forward slashes (lowercased on Windows)."""
    norm = value.replace("\\", "/")
    while "//" in norm:
        norm = norm.replace("//", "/")
    if os.name == "nt":
        norm = norm.lower()
    return norm


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Convert a glob pattern supporting ``**``, ``*``, and ``?`` to a regex."""
    norm = _normalize_posix(pattern.strip())
    if norm.startswith("./"):
        norm = norm[2:]

    regex_parts: list[str] = ["^"]
    i = 0
    n = len(norm)
    while i < n:
        ch = norm[i]
        if ch == "*":
            if i + 1 < n and norm[i + 1] == "*":
                if i + 2 < n and norm[i + 2] == "/":
                    regex_parts.append("(?:.*/)?")
                    i += 3
                else:
                    regex_parts.append(".*")
                    i += 2
            else:
                regex_parts.append("[^/]*")
                i += 1
        elif ch == "?":
            regex_parts.append("[^/]")
            i += 1
        else:
            regex_parts.append(re.escape(ch))
            i += 1
    regex_parts.append("$")
    flags = re.IGNORECASE if os.name == "nt" else 0
    return re.compile("".join(regex_parts), flags)


def _path_candidates(raw_path: str, workspace_dir: Path, repo_root: Path) -> list[str]:
    """Build normalized full and repo/workspace-relative POSIX candidates for matching."""
    candidates: list[str] = []
    expanded = Path(os.path.expanduser(raw_path))
    if not expanded.is_absolute():
        resolved = (workspace_dir / expanded).resolve(strict=False)
    else:
        resolved = expanded.resolve(strict=False)

    raw_posix = _normalize_posix(raw_path)
    if raw_posix.startswith("./"):
        raw_posix = raw_posix[2:]
    candidates.append(raw_posix)

    res_posix = _normalize_posix(str(resolved))
    candidates.append(res_posix)

    for base in (repo_root.resolve(strict=False), workspace_dir.resolve(strict=False)):
        try:
            rel = resolved.relative_to(base)
            rel_posix = _normalize_posix(rel.as_posix())
            if rel_posix not in candidates:
                candidates.append(rel_posix)
        except ValueError:
            # Case-insensitive fallback on Windows if drive letter differs
            base_posix = _normalize_posix(str(base)).rstrip("/")
            if res_posix.startswith(base_posix + "/"):
                rel_posix = res_posix[len(base_posix) + 1 :]
                if rel_posix not in candidates:
                    candidates.append(rel_posix)

    return candidates


def _matches_any_pattern(
    raw_path: str,
    patterns: tuple[str, ...],
    workspace_dir: Path,
    repo_root: Path,
) -> str | None:
    candidates = _path_candidates(raw_path, workspace_dir, repo_root)
    for pattern in patterns:
        compiled = _glob_to_regex(pattern)
        for cand in candidates:
            if compiled.match(cand):
                return pattern
    return None


def _is_within_dir(target: Path, base: Path) -> bool:
    t_res = target.resolve(strict=False)
    b_res = base.resolve(strict=False)
    try:
        t_res.relative_to(b_res)
        return True
    except ValueError:
        t_posix = _normalize_posix(str(t_res)).rstrip("/")
        b_posix = _normalize_posix(str(b_res)).rstrip("/")
        return t_posix == b_posix or t_posix.startswith(b_posix + "/")


def _extract_paths(
    tool_call: dict[str, Any],
    args: dict[str, Any],
    arg_keys: tuple[str, ...],
) -> list[str]:
    found: list[str] = []
    locations = tool_call.get("locations")
    if isinstance(locations, list):
        for loc in locations:
            if isinstance(loc, dict) and isinstance(loc.get("path"), str) and loc["path"].strip():
                found.append(loc["path"].strip())
    for key in arg_keys:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            s = val.strip()
            if s not in found:
                found.append(s)
    return found


def evaluate_permission(
    tool_call: dict[str, Any],
    policy: PermissionPolicy,
    workspace_dir: Path,
    repo_root: Path,
) -> PolicyDecision:
    """Evaluate an ACP ``session/request_permission`` ``toolCall`` payload."""
    name = str(tool_call.get("name") or "").strip()
    kind = str(tool_call.get("kind") or "").strip().lower()
    raw_args = tool_call.get("args")
    if not isinstance(raw_args, dict):
        raw_input = tool_call.get("rawInput")
        raw_args = raw_input if isinstance(raw_input, dict) else {}

    # 1. Always block nested subagent/router recursion (even under allow_all).
    if name in _RECURSION_TOOL_NAMES:
        return PolicyDecision(False, f"recursion blocked: {name}")

    server_name = str(raw_args.get("ServerName") or raw_args.get("serverName") or "").strip()
    tool_name = str(raw_args.get("ToolName") or raw_args.get("toolName") or "").strip()
    if name == "call_mcp_tool" or server_name:
        if ROUTER_IDENTIFIER_RE.search(server_name) or tool_name in _RECURSION_TOOL_NAMES:
            return PolicyDecision(False, f"recursion blocked: mcp {server_name}/{tool_name}")

    if policy.mode == "allow_all":
        return PolicyDecision(True, "mode=allow_all")

    # 2. Non-router MCP tools (e.g. squad_state_* / squad_decide).
    if name == "call_mcp_tool" or server_name:
        return PolicyDecision(True, f"mcp:{server_name or 'unknown'}/{tool_name or name}")

    # 3. Read / search tools.
    if kind in {"read", "search"} or name in _READ_TOOL_NAMES:
        paths = _extract_paths(tool_call, raw_args, _READ_PATH_KEYS)
        for p in paths:
            matched = _matches_any_pattern(p, policy.protected_path_patterns, workspace_dir, repo_root)
            if matched:
                return PolicyDecision(False, f"protected path ({matched}): {p}")
        return PolicyDecision(True, f"read:{name or kind}")

    # 4. Edit / write / delete tools.
    if kind in {"edit", "write", "delete"} or name in _WRITE_TOOL_NAMES:
        if policy.mode == "read_only":
            return PolicyDecision(False, "mode=read_only blocks writes")
        if not policy.allow_writes:
            return PolicyDecision(False, "writes disabled by policy")

        paths = _extract_paths(tool_call, raw_args, _WRITE_PATH_KEYS)
        if not paths:
            return PolicyDecision(False, "write denied: no target path provided")

        for p in paths:
            expanded = Path(os.path.expanduser(p))
            resolved = expanded if expanded.is_absolute() else (workspace_dir / expanded)
            if not policy.allow_outside_workspace_writes:
                if not (
                    _is_within_dir(resolved, workspace_dir)
                    or _is_within_dir(resolved, repo_root)
                ):
                    return PolicyDecision(False, f"write outside workspace blocked: {p}")

            matched_protected = _matches_any_pattern(
                p, policy.protected_path_patterns, workspace_dir, repo_root
            )
            if matched_protected:
                return PolicyDecision(False, f"protected path ({matched_protected}): {p}")

            if policy.allowed_write_paths:
                matched_allowed = _matches_any_pattern(
                    p, policy.allowed_write_paths, workspace_dir, repo_root
                )
                if not matched_allowed:
                    return PolicyDecision(False, f"path not in allowed_write_paths: {p}")

        return PolicyDecision(True, f"write:{name or kind}")

    # 5. Shell execution tools.
    if kind == "execute" or name in _SHELL_TOOL_NAMES:
        if policy.mode == "read_only":
            return PolicyDecision(False, "mode=read_only blocks shell execution")
        if not policy.allow_shell:
            return PolicyDecision(False, "shell execution disabled by policy")

        bypass = raw_args.get("BypassSandbox")
        if bypass is True or str(bypass).strip().lower() == "true":
            if not policy.allow_bypass_sandbox:
                return PolicyDecision(False, "BypassSandbox blocked by policy")

        cmd = str(
            raw_args.get("CommandLine")
            or raw_args.get("command")
            or tool_call.get("title")
            or ""
        ).strip()
        if not cmd:
            return PolicyDecision(False, "shell denied: empty command")

        for pattern in policy.denied_command_patterns:
            if re.search(pattern, cmd, re.IGNORECASE):
                return PolicyDecision(False, f"command matched denied pattern: {pattern}")

        if policy.allowed_command_prefixes:
            segments = [seg.strip() for seg in _SEGMENT_SPLIT_RE.split(cmd) if seg.strip()]
            for seg in segments:
                matched_prefix = any(
                    seg == prefix or seg.startswith(prefix + " ") or seg.startswith(prefix + "\t")
                    for prefix in policy.allowed_command_prefixes
                )
                if not matched_prefix:
                    return PolicyDecision(
                        False, f"command segment not in allowed_command_prefixes: {seg}"
                    )

        return PolicyDecision(True, "shell:allowed")

    # 6. Unknown tools fail closed.
    return PolicyDecision(False, f"unrecognized tool '{name}' (kind='{kind}')")
