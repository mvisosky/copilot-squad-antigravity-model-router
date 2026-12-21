"""Hard-pinned model, thinking-level, and policy-gated ACP MCP router for Copilot Squad on Antigravity."""

import json
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _dist_version
from pathlib import Path

from squad_model_router.config import (
    ALLOWED_BACKENDS,
    ALLOWED_CLEANUP_MODES,
    DEFAULT_IDLE_TIMEOUT_SECONDS,
    DEFAULT_MCP_WAIT_SLICE_SECONDS,
    THINKING_ORDER,
    ResolvedRoute,
    find_repo_root,
    load_routing_config,
    resolve_route,
)
from squad_model_router.policy import PermissionPolicy, PolicyDecision

def _resolve_version() -> str:
    try:
        return _dist_version("squad-model-router")
    except PackageNotFoundError:
        pass
    try:
        manifest_path = Path(__file__).resolve().parents[3] / "plugin.json"
        if manifest_path.is_file():
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            ver = data.get("version")
            if isinstance(ver, str) and ver.strip():
                return ver.strip()
    except (OSError, ValueError, IndexError):
        pass
    return "0.0.0+unknown"


__version__ = _resolve_version()

__all__ = [
    "__version__",
    "ALLOWED_BACKENDS",
    "ALLOWED_CLEANUP_MODES",
    "DEFAULT_IDLE_TIMEOUT_SECONDS",
    "DEFAULT_MCP_WAIT_SLICE_SECONDS",
    "THINKING_ORDER",
    "PermissionPolicy",
    "PolicyDecision",
    "ResolvedRoute",
    "find_repo_root",
    "load_routing_config",
    "resolve_route",
]
