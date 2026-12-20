"""Hard-pinned model & thinking-level MCP router for Copilot Squad on Antigravity."""

from squad_model_router.config import (
    ALLOWED_BACKENDS,
    ALLOWED_CLI_OUTPUT_FORMATS,
    THINKING_ORDER,
    ResolvedRoute,
    find_repo_root,
    load_routing_config,
    resolve_route,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "ALLOWED_BACKENDS",
    "ALLOWED_CLI_OUTPUT_FORMATS",
    "THINKING_ORDER",
    "ResolvedRoute",
    "find_repo_root",
    "load_routing_config",
    "resolve_route",
]
