"""Unit tests for routing configuration loading, defaults, overrides, and clamping."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from squad_model_router.config import resolve_route

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
UNIVERSAL_ROUTING_PATH = PLUGIN_ROOT / "templates" / "routing.default.json"
EXAMPLE_ROUTING_PATH = PLUGIN_ROOT / "examples" / "routing" / "routing.example.json"


def _load_universal_config() -> dict:
    return json.loads(UNIVERSAL_ROUTING_PATH.read_text(encoding="utf-8"))


def _load_example_config() -> dict:
    return json.loads(EXAMPLE_ROUTING_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("member", "expected_model", "expected_thinking"),
    [
        ("scribe", "gemini-helium", "LOW"),
        ("ralph", "gemini-4-hydrogen", "MEDIUM"),
        ("rai", "gemini-4-carbon", "HIGH"),
        ("fact-checker", "gemini-4-carbon", "HIGH"),
    ],
)
def test_universal_builtin_routes(
    member: str,
    expected_model: str,
    expected_thinking: str,
) -> None:
    route = resolve_route(_load_universal_config(), member)
    assert route.backend == "acp"
    assert route.model == expected_model
    assert route.thinking == expected_thinking
    assert route.clamped_from is None
    assert route.used_fallback is False
    assert route.stream_logs is True
    assert route.acp_sandbox is False
    assert route.permissions.mode == "policy"


@pytest.mark.parametrize(
    ("member", "expected_model", "expected_thinking"),
    [
        ("ripley", "gemini-4-carbon", "HIGH"),
        ("dallas", "gemini-4-neon", "HIGH"),
        ("parker", "gemini-4-hydrogen", "HIGH"),
        ("lambert", "gemini-helium", "MEDIUM"),
        ("scribe", "gemini-helium", "LOW"),
        ("ralph", "gemini-4-hydrogen", "MEDIUM"),
        ("rai", "gemini-4-carbon", "HIGH"),
        ("fact-checker", "gemini-4-carbon", "HIGH"),
    ],
)
def test_example_cast_member_pinned_routes(
    member: str,
    expected_model: str,
    expected_thinking: str,
) -> None:
    route = resolve_route(_load_example_config(), member)
    assert route.backend == "acp"
    assert route.model == expected_model
    assert route.thinking == expected_thinking
    assert route.clamped_from is None
    assert route.used_fallback is False


def test_unknown_member_falls_back_to_default() -> None:
    route = resolve_route(_load_universal_config(), "mystery-member")
    assert route.model == "gemini-4-hydrogen"
    assert route.thinking == "MEDIUM"
    assert route.used_fallback is True


def test_model_and_thinking_overrides() -> None:
    route = resolve_route(
        _load_example_config(),
        "dallas",
        model_override="gemini-4-hydrogen",
        thinking_override="xhigh",
    )
    assert route.model == "gemini-4-hydrogen"
    assert route.thinking == "XHIGH"
    assert route.clamped_from is None


def test_carbon_xhigh_is_clamped_to_high() -> None:
    route = resolve_route(
        _load_example_config(),
        "ripley",
        thinking_override="XHIGH",
    )
    assert route.model == "gemini-4-carbon"
    assert route.thinking == "HIGH"
    assert route.clamped_from == "XHIGH"


def test_invalid_thinking_level_raises() -> None:
    with pytest.raises(ValueError, match="Invalid thinking level"):
        resolve_route(_load_universal_config(), "scribe", thinking_override="TURBO")


@pytest.mark.parametrize("legacy_backend", ["cli", "sdk"])
def test_legacy_backends_raise_helpful_error(legacy_backend: str) -> None:
    config = _load_universal_config()
    config["backend"] = legacy_backend
    with pytest.raises(ValueError, match="no longer supported"):
        resolve_route(config, "scribe")


def test_invalid_backend_raises() -> None:
    config = _load_universal_config()
    config["backend"] = "grpc"
    with pytest.raises(ValueError, match="Invalid backend"):
        resolve_route(config, "scribe")


def test_stream_logs_and_acp_sandbox_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _load_universal_config()
    monkeypatch.setenv("SQUAD_STREAM_LOGS", "false")
    monkeypatch.setenv("SQUAD_ACP_SANDBOX", "true")
    route = resolve_route(config, "scribe")
    assert route.stream_logs is False
    assert route.acp_sandbox is True


def test_member_permission_override_applied() -> None:
    config = _load_universal_config()
    config["members"]["rai"]["permissions"] = {"mode": "read_only"}
    rai_route = resolve_route(config, "rai")
    scribe_route = resolve_route(config, "scribe")
    assert rai_route.permissions.mode == "read_only"
    assert scribe_route.permissions.mode == "policy"


def test_cleanup_conversations_modes_and_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _load_universal_config()
    assert resolve_route(config, "scribe").cleanup_conversations == "always"

    config["cleanup_conversations"] = False
    assert resolve_route(config, "scribe").cleanup_conversations == "never"

    config["cleanup_conversations"] = "on_success"
    assert resolve_route(config, "scribe").cleanup_conversations == "on_success"

    monkeypatch.setenv("SQUAD_CLEANUP_CONVERSATIONS", "always")
    assert resolve_route(config, "scribe").cleanup_conversations == "always"

    monkeypatch.delenv("SQUAD_CLEANUP_CONVERSATIONS")
    config["cleanup_conversations"] = "invalid-mode"
    with pytest.raises(ValueError, match="Invalid cleanup_conversations"):
        resolve_route(config, "scribe")
