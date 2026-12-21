"""Routing configuration loading, validation, model-cap clamping, and permission policy."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from squad_model_router.policy import PermissionPolicy, resolve_permission_policy

THINKING_ORDER: tuple[str, ...] = ("LOW", "MEDIUM", "HIGH", "XHIGH")
ALLOWED_BACKENDS: frozenset[str] = frozenset({"acp"})
ALLOWED_CLEANUP_MODES: frozenset[str] = frozenset({"always", "on_success", "never"})
DEFAULT_TIMEOUT_SECONDS = 600
DEFAULT_MCP_WAIT_SLICE_SECONDS = 120
DEFAULT_IDLE_TIMEOUT_SECONDS = 180


@dataclass(frozen=True)
class ResolvedRoute:
    """Fully resolved routing target for a single Squad specialist invocation."""

    member: str
    backend: str
    model: str
    thinking: str
    clamped_from: str | None
    used_fallback: bool
    timeout_seconds: int
    mcp_wait_slice_seconds: int = DEFAULT_MCP_WAIT_SLICE_SECONDS
    idle_timeout_seconds: int | None = DEFAULT_IDLE_TIMEOUT_SECONDS
    stream_logs: bool = True
    acp_sandbox: bool = False
    cleanup_conversations: str = "always"
    permissions: PermissionPolicy = field(default_factory=PermissionPolicy)


def _safe_home_dir() -> Path | None:
    """Return the resolved user home directory, or None if unavailable."""
    try:
        return Path.home().resolve()
    except (RuntimeError, OSError):
        return None


def find_repo_root(start_dir: str | Path | None = None) -> Path:
    """Walk upward from ``start_dir`` to find the Squad repository root."""
    current = Path(start_dir).resolve() if start_dir else Path.cwd().resolve()
    if current.is_file():
        current = current.parent

    # Pass 1: prefer explicit .squad/routing.json
    for candidate in (current, *current.parents):
        if (candidate / ".squad" / "routing.json").is_file():
            return candidate

    # Pass 2: .squad directory (skip global $HOME/.squad without routing.json)
    home_dir = _safe_home_dir()
    for candidate in (current, *current.parents):
        if home_dir is not None and candidate == home_dir:
            continue
        if (candidate / ".squad").is_dir():
            return candidate

    # Pass 3: .git marker
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate

    return current


def load_routing_config(repo_root: Path) -> dict[str, Any]:
    """Load and parse ``<repo_root>/.squad/routing.json``."""
    config_path = repo_root / ".squad" / "routing.json"
    if not config_path.is_file():
        raise FileNotFoundError(
            f"Squad routing config not found at {config_path}. "
            "Copy templates/routing.default.json to .squad/routing.json."
        )
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {config_path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {config_path}.")
    return data


def _normalize_thinking(raw: str, allowed: tuple[str, ...]) -> str:
    value = raw.strip().upper()
    if value not in THINKING_ORDER or value not in allowed:
        raise ValueError(
            f"Invalid thinking level '{raw}'. Allowed values: {', '.join(allowed)}."
        )
    return value


def _parse_bool_env(env_name: str, fallback: Any, default: bool) -> bool:
    raw = os.environ.get(env_name)
    if raw is not None and raw.strip() != "":
        norm = raw.strip().lower()
        if norm in {"1", "true", "yes", "on"}:
            return True
        if norm in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"Invalid boolean value for {env_name}: '{raw}'.")
    if fallback is None:
        return default
    if isinstance(fallback, bool):
        return fallback
    raise ValueError(f"Expected boolean value for setting overridden by {env_name}, got {fallback!r}.")


def _parse_cleanup_mode(raw: Any) -> str:
    if raw is None:
        return "always"
    if isinstance(raw, bool):
        return "always" if raw else "never"
    if isinstance(raw, str):
        norm = raw.strip().lower()
        if norm == "":
            return "always"
        if norm in {"1", "true", "yes", "always"}:
            return "always"
        if norm in {"on_success", "on-success"}:
            return "on_success"
        if norm in {"0", "false", "no", "never"}:
            return "never"
    raise ValueError(
        f"Invalid cleanup_conversations value: {raw!r}. "
        "Allowed values: true/'always', 'on_success', false/'never'."
    )


def resolve_route(
    config: dict[str, Any],
    member: str,
    model_override: str | None = None,
    thinking_override: str | None = None,
) -> ResolvedRoute:
    """Resolve a Squad member's ACP model slug, thinking level, and permission policy.

    Applies per-call overrides, validates thinking level against allowed values,
    and clamps any model that exceeds its configured ``model_caps[model].max_thinking``.
    """
    normalized_member = member.strip().lower()
    if not normalized_member:
        raise ValueError("Squad member name must be non-empty.")

    backend = str(config.get("backend", "acp")).strip().lower()
    if backend in {"cli", "sdk"}:
        raise ValueError(
            f"Backend '{backend}' is no longer supported. squad-model-router now uses "
            "the unified 'acp' backend (agy acp). Remove 'backend' or set '\"backend\": \"acp\"' "
            "in .squad/routing.json."
        )
    if backend not in ALLOWED_BACKENDS:
        raise ValueError(
            f"Invalid backend '{backend}'. Allowed values: {', '.join(sorted(ALLOWED_BACKENDS))}."
        )

    stream_logs = _parse_bool_env("SQUAD_STREAM_LOGS", config.get("stream_logs"), True)
    acp_sandbox = _parse_bool_env("SQUAD_ACP_SANDBOX", config.get("acp_sandbox"), False)
    raw_cleanup = os.environ.get("SQUAD_CLEANUP_CONVERSATIONS")
    cleanup_conversations = _parse_cleanup_mode(
        raw_cleanup if raw_cleanup is not None and raw_cleanup.strip() != "" else config.get("cleanup_conversations")
    )

    raw_allowed = config.get("allowed_thinking_levels", list(THINKING_ORDER))
    if not isinstance(raw_allowed, list) or not raw_allowed:
        raise ValueError("allowed_thinking_levels must be a non-empty list.")
    allowed_levels = tuple(
        lvl for lvl in (str(x).strip().upper() for x in raw_allowed) if lvl in THINKING_ORDER
    )
    if not allowed_levels:
        raise ValueError(
            f"allowed_thinking_levels contains no supported values: {raw_allowed}."
        )

    timeout_seconds = int(config.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be a positive integer.")

    raw_wait_slice = os.environ.get("SQUAD_MCP_WAIT_SLICE_SECONDS")
    if raw_wait_slice is not None and raw_wait_slice.strip() != "":
        wait_slice_source: Any = raw_wait_slice.strip()
        wait_slice_label = "SQUAD_MCP_WAIT_SLICE_SECONDS"
    else:
        wait_slice_source = config.get("mcp_wait_slice_seconds", DEFAULT_MCP_WAIT_SLICE_SECONDS)
        wait_slice_label = "mcp_wait_slice_seconds"
    if isinstance(wait_slice_source, bool):
        raise ValueError(f"{wait_slice_label} must be a positive integer.")
    try:
        mcp_wait_slice_seconds = int(wait_slice_source)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Invalid {wait_slice_label} value: {wait_slice_source!r}. Must be a positive integer."
        ) from exc
    if mcp_wait_slice_seconds <= 0:
        raise ValueError(f"{wait_slice_label} must be a positive integer.")

    raw_idle = os.environ.get("SQUAD_IDLE_TIMEOUT_SECONDS")
    if raw_idle is not None and raw_idle.strip() != "":
        idle_source: Any = raw_idle.strip()
        idle_label = "SQUAD_IDLE_TIMEOUT_SECONDS"
    else:
        idle_source = config.get("idle_timeout_seconds", DEFAULT_IDLE_TIMEOUT_SECONDS)
        idle_label = "idle_timeout_seconds"
    if idle_source is None or idle_source is False:
        idle_timeout_seconds: int | None = None
    elif idle_source is True:
        raise ValueError(f"{idle_label} must be a non-negative integer, 0, null, or false.")
    elif isinstance(idle_source, str) and idle_source.strip().lower() in {"0", "none", "off", "false"}:
        idle_timeout_seconds = None
    else:
        try:
            parsed_idle = int(idle_source)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid {idle_label} value: {idle_source!r}. "
                "Must be a non-negative integer, 0, null, or false."
            ) from exc
        if parsed_idle < 0:
            raise ValueError(f"{idle_label} must be a non-negative integer (0 disables).")
        idle_timeout_seconds = None if parsed_idle == 0 else parsed_idle

    members = config.get("members", {})
    if not isinstance(members, dict):
        raise ValueError("members must be a JSON object.")

    normalized_members = {str(k).strip().lower(): v for k, v in members.items()}
    if normalized_member in normalized_members:
        entry = normalized_members[normalized_member]
        used_fallback = False
    else:
        entry = config.get("default")
        used_fallback = True
        if not isinstance(entry, dict):
            raise KeyError(
                f"Member '{normalized_member}' not found in routing.json and no 'default' entry is defined."
            )

    if not isinstance(entry, dict):
        raise ValueError(f"Routing entry for '{normalized_member}' must be a JSON object.")

    raw_model = (
        model_override.strip()
        if model_override and model_override.strip()
        else str(entry.get("model", "")).strip()
    )
    if not raw_model:
        raise ValueError(f"No model slug resolved for member '{normalized_member}'.")

    raw_thinking = (
        thinking_override.strip()
        if thinking_override and thinking_override.strip()
        else str(entry.get("thinking", "MEDIUM")).strip()
    )
    thinking = _normalize_thinking(raw_thinking, allowed_levels)

    # Apply per-model thinking caps (e.g. gemini-4-carbon max HIGH).
    clamped_from: str | None = None
    model_caps = config.get("model_caps", {})
    if isinstance(model_caps, dict):
        cap_entry = model_caps.get(raw_model)
        if isinstance(cap_entry, dict) and cap_entry.get("max_thinking"):
            max_thinking = _normalize_thinking(
                str(cap_entry["max_thinking"]), THINKING_ORDER
            )
            if THINKING_ORDER.index(thinking) > THINKING_ORDER.index(max_thinking):
                clamped_from = thinking
                thinking = max_thinking

    permissions = resolve_permission_policy(config, entry if not used_fallback else None)

    return ResolvedRoute(
        member=normalized_member,
        backend=backend,
        model=raw_model,
        thinking=thinking,
        clamped_from=clamped_from,
        used_fallback=used_fallback,
        timeout_seconds=timeout_seconds,
        mcp_wait_slice_seconds=mcp_wait_slice_seconds,
        idle_timeout_seconds=idle_timeout_seconds,
        stream_logs=stream_logs,
        acp_sandbox=acp_sandbox,
        cleanup_conversations=cleanup_conversations,
        permissions=permissions,
    )
