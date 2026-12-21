"""Hard-pinned model, thinking-level, and policy-gated ACP MCP router for Copilot Squad on Antigravity."""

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

__version__ = "0.2.0"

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
