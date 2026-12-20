"""Clean-context prompt assembly for dispatched Squad specialists."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from squad_model_router.config import ResolvedRoute


def _load_squad_config(repo_root: Path) -> dict[str, Any]:
    config_path = repo_root / ".squad" / "config.json"
    if not config_path.is_file():
        return {}
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def resolve_state_backend(squad_config: dict[str, Any]) -> str:
    """Resolve Squad's active state backend name (defaults to ``local``)."""
    raw = squad_config.get("stateBackend") or os.environ.get("SQUAD_STATE_BACKEND") or "local"
    value = str(raw).strip().lower()
    return value or "local"


def resolve_team_squad_dir(repo_root: Path, squad_config: dict[str, Any]) -> Path:
    """Resolve the effective ``.squad`` directory, honoring ``teamRoot`` if configured."""
    local_squad_dir = (repo_root / ".squad").resolve()
    team_root = squad_config.get("teamRoot")
    if not isinstance(team_root, str):
        return local_squad_dir

    trimmed = team_root.strip()
    if not trimmed or trimmed == ".":
        return local_squad_dir

    raw_path = Path(trimmed)
    candidate = (repo_root / raw_path).resolve() if not raw_path.is_absolute() else raw_path.resolve()

    if (candidate / ".squad").is_dir():
        return (candidate / ".squad").resolve()
    if (
        candidate.name == ".squad"
        or (candidate / "agents").is_dir()
        or (candidate / "team.md").is_file()
    ):
        return candidate
    return (candidate / ".squad").resolve()


def _list_available_charters(team_squad_dir: Path) -> list[str]:
    agents_dir = team_squad_dir / "agents"
    if not agents_dir.is_dir():
        return []
    return sorted(
        child.name
        for child in agents_dir.iterdir()
        if child.is_dir() and (child / "charter.md").is_file()
    )


def assemble_prompt(
    repo_root: Path,
    workspace_dir: Path,
    route: ResolvedRoute,
    task: str,
    decisions: str | None = None,
) -> str:
    """Build a fresh, self-contained specialist prompt with charter and decisions."""
    squad_config = _load_squad_config(repo_root)
    state_backend = resolve_state_backend(squad_config)
    team_squad_dir = resolve_team_squad_dir(repo_root, squad_config)
    local_squad_dir = (repo_root / ".squad").resolve()

    charter_path = team_squad_dir / "agents" / route.member / "charter.md"
    if not charter_path.is_file():
        available = _list_available_charters(team_squad_dir)
        available_str = ", ".join(available) if available else "(none found)"
        raise FileNotFoundError(
            f"Charter not found for Squad member '{route.member}' at {charter_path}. "
            f"Available members: {available_str}."
        )

    charter_text = charter_path.read_text(encoding="utf-8").strip()

    if state_backend == "local":
        decisions_path = team_squad_dir / "decisions.md"
        decisions_text = (
            decisions_path.read_text(encoding="utf-8").strip()
            if decisions_path.is_file()
            else "_No recorded team decisions found._"
        )
    else:
        decisions_text = (
            f"_Team decisions live in Squad's `{state_backend}` state backend "
            "(not in the working tree). Call `squad_state_read(\"decisions.md\")` "
            "before starting work and honor any task-specific decisions passed below._"
        )

    clamp_note = (
        f" (clamped from {route.clamped_from} by model cap)"
        if route.clamped_from
        else ""
    )
    fallback_note = " (fallback default route)" if route.used_fallback else ""

    execution_lines = [
        f"- **Member:** `{route.member}`{fallback_note}",
        f"- **Backend:** `{route.backend}`",
        f"- **State Backend:** `{state_backend}`",
        f"- **Pinned Model:** `{route.model}`",
        f"- **Thinking Level:** `{route.thinking}`{clamp_note}",
        f"- **TEAM ROOT:** `{repo_root}`",
    ]
    if team_squad_dir != local_squad_dir:
        execution_lines.append(f"- **LINKED TEAM SQUAD DIR:** `{team_squad_dir}`")
    execution_lines.append(f"- **WORKSPACE DIR:** `{workspace_dir}`")

    sections = [
        f"# Squad Specialist Assignment: {route.member}",
        "",
        "## Execution Context",
        *execution_lines,
        "",
        "## Member Charter",
        charter_text,
        "",
        "## Team Decisions (`.squad/decisions.md`)",
        decisions_text,
    ]

    if decisions and decisions.strip():
        sections.extend(
            [
                "",
                "## Task-Specific Decisions",
                decisions.strip(),
            ]
        )

    sections.extend(
        [
            "",
            "## Operational & State Rules",
            "- Resolve static `.squad/` paths relative to `LINKED TEAM SQUAD DIR` (if set) or `TEAM ROOT` above.",
            "- Use `squad_state_*` MCP tools for runtime state and `squad_decide` to record durable decisions.",
            "- Never read or write runtime state files (`decisions.md`, decisions inbox, histories) directly on disk—especially when `stateBackend` is non-local (`orphan`, `two-layer`, `sqlite`, or a custom `StorageProvider`).",
            "- Never modify `.squad/casting/*` checksummed files.",
            "- Stay strictly within the deliverables and file scope specified in the assignment.",
            "- **No nested delegation:** Do NOT call `run_squad_agent`, `invoke_subagent`, or spawn subagents. Complete your assigned work directly and report back concisely.",
            "",
            "## Assignment",
            task.strip(),
        ]
    )

    return "\n".join(sections) + "\n"
