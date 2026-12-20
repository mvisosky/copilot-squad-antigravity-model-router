"""Tests for universal defaults, example cast routing, overrides, and Carbon clamping."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from squad_model_router.config import resolve_route

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROUTING = PLUGIN_ROOT / "templates" / "routing.default.json"
EXAMPLE_ROUTING = PLUGIN_ROOT / "examples" / "routing" / "routing.example.json"


def _load_default_config() -> dict:
    return json.loads(DEFAULT_ROUTING.read_text(encoding="utf-8"))


def _load_example_config() -> dict:
    return json.loads(EXAMPLE_ROUTING.read_text(encoding="utf-8"))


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
    member: str, expected_model: str, expected_thinking: str
) -> None:
    cfg = _load_default_config()
    route = resolve_route(cfg, member)
    assert route.member == member
    assert route.backend == "cli"
    assert route.model == expected_model
    assert route.thinking == expected_thinking
    assert route.clamped_from is None
    assert route.used_fallback is False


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
    member: str, expected_model: str, expected_thinking: str
) -> None:
    cfg = _load_example_config()
    route = resolve_route(cfg, member)
    assert route.member == member
    assert route.backend == "cli"
    assert route.model == expected_model
    assert route.thinking == expected_thinking
    assert route.clamped_from is None
    assert route.used_fallback is False


def test_unknown_member_falls_back_to_default() -> None:
    cfg = _load_default_config()
    route = resolve_route(cfg, "new-specialist")
    assert route.model == "gemini-4-hydrogen"
    assert route.thinking == "MEDIUM"
    assert route.used_fallback is True
    assert route.clamped_from is None


def test_model_and_thinking_overrides() -> None:
    cfg = _load_example_config()
    escalated_lead = resolve_route(
        cfg,
        "ripley",
        model_override="gemini-4-neon",
        thinking_override="xhigh",
    )
    assert escalated_lead.model == "gemini-4-neon"
    assert escalated_lead.thinking == "XHIGH"
    assert escalated_lead.clamped_from is None

    escalated_dev = resolve_route(cfg, "dallas", thinking_override="XHIGH")
    assert escalated_dev.model == "gemini-4-neon"
    assert escalated_dev.thinking == "XHIGH"
    assert escalated_dev.clamped_from is None


def test_carbon_xhigh_is_clamped_to_high() -> None:
    cfg = _load_example_config()

    lead_clamped = resolve_route(cfg, "ripley", thinking_override="XHIGH")
    assert lead_clamped.model == "gemini-4-carbon"
    assert lead_clamped.thinking == "HIGH"
    assert lead_clamped.clamped_from == "XHIGH"

    dev_clamped = resolve_route(
        cfg,
        "dallas",
        model_override="gemini-4-carbon",
        thinking_override="XHIGH",
    )
    assert dev_clamped.model == "gemini-4-carbon"
    assert dev_clamped.thinking == "HIGH"
    assert dev_clamped.clamped_from == "XHIGH"


def test_invalid_thinking_level_raises() -> None:
    cfg = _load_default_config()
    with pytest.raises(ValueError, match="Invalid thinking level"):
        resolve_route(cfg, "scribe", thinking_override="ULTRA")


def test_invalid_backend_raises() -> None:
    cfg = _load_default_config()
    cfg["backend"] = "unknown"
    with pytest.raises(ValueError, match="Invalid backend"):
        resolve_route(cfg, "scribe")


def test_cli_output_format_defaults_and_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SQUAD_CLI_OUTPUT_FORMAT", raising=False)
    cfg = _load_default_config()
    assert resolve_route(cfg, "scribe").cli_output_format == "stream-json"

    cfg["cli_output_format"] = "json"
    assert resolve_route(cfg, "scribe").cli_output_format == "json"

    monkeypatch.setenv("SQUAD_CLI_OUTPUT_FORMAT", "stream-json")
    assert resolve_route(cfg, "scribe").cli_output_format == "stream-json"

    monkeypatch.setenv("SQUAD_CLI_OUTPUT_FORMAT", "yaml")
    with pytest.raises(ValueError, match="Invalid cli_output_format"):
        resolve_route(cfg, "scribe")
