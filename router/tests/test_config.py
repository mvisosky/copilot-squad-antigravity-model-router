"""Unit tests for routing configuration loading, defaults, overrides, and clamping."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from squad_model_router.config import find_repo_root, resolve_route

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


def test_mcp_wait_slice_seconds_config_and_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _load_universal_config()
    assert resolve_route(config, "scribe").mcp_wait_slice_seconds == 120

    config["mcp_wait_slice_seconds"] = 90
    assert resolve_route(config, "scribe").mcp_wait_slice_seconds == 90

    monkeypatch.setenv("SQUAD_MCP_WAIT_SLICE_SECONDS", "60")
    assert resolve_route(config, "scribe").mcp_wait_slice_seconds == 60

    monkeypatch.delenv("SQUAD_MCP_WAIT_SLICE_SECONDS")
    for bad in (0, -5, "abc"):
        config["mcp_wait_slice_seconds"] = bad
        with pytest.raises(ValueError, match="mcp_wait_slice_seconds"):
            resolve_route(config, "scribe")


def test_idle_timeout_seconds_config_and_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _load_universal_config()
    assert resolve_route(config, "scribe").idle_timeout_seconds == 180

    config["idle_timeout_seconds"] = 90
    assert resolve_route(config, "scribe").idle_timeout_seconds == 90

    for disabled in (0, None, False):
        config["idle_timeout_seconds"] = disabled
        assert resolve_route(config, "scribe").idle_timeout_seconds is None

    monkeypatch.setenv("SQUAD_IDLE_TIMEOUT_SECONDS", "45")
    assert resolve_route(config, "scribe").idle_timeout_seconds == 45

    for env_disabled in ("0", "off", "none", "false"):
        monkeypatch.setenv("SQUAD_IDLE_TIMEOUT_SECONDS", env_disabled)
        assert resolve_route(config, "scribe").idle_timeout_seconds is None

    monkeypatch.delenv("SQUAD_IDLE_TIMEOUT_SECONDS")
    for bad in (-1, True, "abc"):
        config["idle_timeout_seconds"] = bad
        with pytest.raises(ValueError, match="idle_timeout_seconds"):
            resolve_route(config, "scribe")


def test_version_synchronized_across_manifest_pyproject_and_package() -> None:
    import re

    from squad_model_router import __version__

    manifest = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
    manifest_version = manifest["version"]

    pyproject_path = PLUGIN_ROOT / "router" / "pyproject.toml"
    pyproject_text = pyproject_path.read_text(encoding="utf-8")
    try:
        import tomllib  # Python 3.11+

        pyproject_version = tomllib.loads(pyproject_text)["project"]["version"]
    except ImportError:
        match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
        assert match is not None, "Could not find version in router/pyproject.toml"
        pyproject_version = match.group(1)

    assert manifest_version == pyproject_version == __version__


def test_find_repo_root_ignores_home_dot_squad_without_routing_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home" / "vscode"
    (fake_home / ".squad").mkdir(parents=True)
    plugin_dir = fake_home / ".gemini" / "config" / "plugins" / "squad-model-router"
    plugin_dir.mkdir(parents=True)

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    # Pass 2 must skip $HOME/.squad when it does not contain routing.json
    assert find_repo_root(plugin_dir) == plugin_dir.resolve()

    # Pass 1 must still match an explicit $HOME/.squad/routing.json
    (fake_home / ".squad" / "routing.json").write_text("{}", encoding="utf-8")
    assert find_repo_root(plugin_dir) == fake_home.resolve()
