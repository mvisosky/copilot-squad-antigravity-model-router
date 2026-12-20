"""FastMCP stdio server exposing `run_squad_agent` for Copilot Squad on Antigravity."""

from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import Context, FastMCP

from squad_model_router.audit import append_audit_record
from squad_model_router.backends import run_via_cli, run_via_sdk
from squad_model_router.config import find_repo_root, load_routing_config, resolve_route
from squad_model_router.prompt import assemble_prompt

mcp = FastMCP("squad-model-router")


def is_recursion_blocked() -> bool:
    """Return True if already running inside a dispatched Squad specialist."""
    active = os.environ.get("SQUAD_SUBAGENT_ACTIVE", "").strip().lower()
    if active in {"1", "true", "yes"}:
        return True
    try:
        depth = int(os.environ.get("SQUAD_ROUTER_DEPTH", "0") or 0)
    except ValueError:
        depth = 0
    return depth >= 1


def _format_header(
    member: str,
    backend: str,
    model: str,
    thinking: str,
    clamped_from: str | None = None,
    used_fallback: bool = False,
) -> str:
    parts = [
        "squad-model-router",
        f"member={member}",
        f"backend={backend}",
        f"model={model}",
        f"thinking={thinking}",
    ]
    if clamped_from:
        parts.append(f"clamped_from={clamped_from}")
    if used_fallback:
        parts.append("fallback=default")
    return "[" + " | ".join(parts) + "]"


async def _emit_log(ctx: Context | None, message: str) -> None:
    """Write timestamped diagnostic log to stderr and FastMCP client context."""
    ts = datetime.now(timezone.utc).isoformat()
    sys.stderr.write(f"{ts} [squad-model-router] {message}\n")
    sys.stderr.flush()
    if ctx is not None:
        try:
            await ctx.info(message)
        except Exception:  # noqa: BLE001
            pass


async def _report_progress(ctx: Context | None, progress: float, total: float) -> None:
    """Emit FastMCP progress notification when a client context is available."""
    if ctx is not None:
        try:
            await ctx.report_progress(progress, total)
        except Exception:  # noqa: BLE001
            pass


@mcp.tool()
async def run_squad_agent(
    member: str,
    task: str,
    decisions: str | None = None,
    workspace_dir: str | None = None,
    model_override: str | None = None,
    thinking_override: str | None = None,
    ctx: Context | None = None,
) -> str:
    """Dispatch a Squad specialist on its hard-pinned Gemini model and thinking level.

    Args:
        member: Squad cast member name (e.g. "architect", "backend", "devops", "qa", "scribe").
        task: Detailed specialist assignment with deliverables, exclusions, and file scope.
        decisions: Optional task-specific decisions to inline alongside `.squad/decisions.md`.
        workspace_dir: Optional working directory (defaults to current directory / repo root).
        model_override: Optional per-call model slug override.
        thinking_override: Optional per-call thinking level override (LOW, MEDIUM, HIGH, XHIGH).
    """
    run_id = uuid.uuid4().hex[:12]
    resolved_workspace = Path(workspace_dir).resolve() if workspace_dir else Path.cwd().resolve()
    repo_root = find_repo_root(resolved_workspace)

    if is_recursion_blocked():
        normalized = member.strip().lower()
        try:
            await append_audit_record(
                repo_root,
                {
                    "event": "blocked",
                    "run_id": run_id,
                    "backend": "guard",
                    "member": normalized,
                    "model": None,
                    "thinking": None,
                    "clamped_from": None,
                    "used_fallback": False,
                    "status": "blocked_recursion",
                    "duration_ms": 0,
                    "conversation_id": None,
                    "usage": None,
                },
            )
        except OSError:
            pass
        await _emit_log(
            ctx,
            f"Blocked nested dispatch member={normalized} run_id={run_id} (SQUAD_SUBAGENT_ACTIVE=1)",
        )
        return (
            "ERROR: Nested subagent dispatch blocked "
            "(SQUAD_SUBAGENT_ACTIVE=1). Complete the assigned task directly "
            "without calling run_squad_agent."
        )

    audit_record: dict[str, Any] = {
        "event": "completed",
        "run_id": run_id,
        "backend": None,
        "cli_output_format": None,
        "stream_log": None,
        "member": member.strip().lower(),
        "model": None,
        "thinking": None,
        "clamped_from": None,
        "used_fallback": False,
        "status": "error",
        "duration_ms": 0,
        "conversation_id": None,
        "usage": None,
    }

    try:
        config = load_routing_config(repo_root)
        route = resolve_route(
            config,
            member,
            model_override=model_override,
            thinking_override=thinking_override,
        )
        if route.backend == "cli" and route.cli_output_format == "stream-json":
            stream_log_rel: str | None = f".squad/logs/runs/{run_id}-{route.member}.jsonl"
            stream_log_path: Path | None = repo_root / ".squad" / "logs" / "runs" / f"{run_id}-{route.member}.jsonl"
        else:
            stream_log_rel = None
            stream_log_path = None

        audit_record.update(
            {
                "backend": route.backend,
                "cli_output_format": route.cli_output_format if route.backend == "cli" else None,
                "stream_log": stream_log_rel,
                "member": route.member,
                "model": route.model,
                "thinking": route.thinking,
                "clamped_from": route.clamped_from,
                "used_fallback": route.used_fallback,
            }
        )

        prompt = assemble_prompt(
            repo_root=repo_root,
            workspace_dir=resolved_workspace,
            route=route,
            task=task,
            decisions=decisions,
        )

        try:
            await append_audit_record(
                repo_root,
                {
                    "event": "started",
                    "run_id": run_id,
                    "backend": route.backend,
                    "cli_output_format": route.cli_output_format if route.backend == "cli" else None,
                    "stream_log": stream_log_rel,
                    "member": route.member,
                    "model": route.model,
                    "thinking": route.thinking,
                    "clamped_from": route.clamped_from,
                    "used_fallback": route.used_fallback,
                    "status": "running",
                },
            )
        except OSError:
            pass

        clamp_suffix = f", clamped_from={route.clamped_from}" if route.clamped_from else ""
        await _emit_log(
            ctx,
            f"Starting {route.member} run_id={run_id} via {route.backend} "
            f"(model={route.model}, thinking={route.thinking}{clamp_suffix})",
        )
        await _report_progress(ctx, 0, 1)

        if route.backend == "cli":
            async def _on_stream_event(summary: str) -> None:
                await _emit_log(ctx, f"{route.member} run_id={run_id} {summary}")

            result = await run_via_cli(
                route,
                prompt,
                resolved_workspace,
                on_event=_on_stream_event,
                stream_log_path=stream_log_path,
            )
        else:
            result = await run_via_sdk(route, prompt, resolved_workspace, repo_root)

        audit_record.update(
            {
                "status": "ok",
                "duration_ms": result.duration_ms,
                "conversation_id": result.conversation_id,
                "usage": result.usage,
            }
        )

        header = _format_header(
            member=route.member,
            backend=route.backend,
            model=route.model,
            thinking=route.thinking,
            clamped_from=route.clamped_from,
            used_fallback=route.used_fallback,
        )
        if route.clamped_from:
            header += (
                f"\n_Note: thinking level was clamped from `{route.clamped_from}` "
                f"to `{route.thinking}` for `{route.model}`._"
            )
        return f"{header}\n\n{result.output}"

    except TimeoutError as exc:
        audit_record["status"] = "timeout"
        audit_record["error"] = str(exc)
        return f"ERROR: {exc}"
    except Exception as exc:  # noqa: BLE001
        audit_record["status"] = "error"
        audit_record["error"] = str(exc)
        return f"ERROR: {exc}"
    finally:
        try:
            await append_audit_record(repo_root, audit_record)
        except OSError:
            pass
        await _emit_log(
            ctx,
            f"Finished {audit_record['member']} run_id={run_id} "
            f"status={audit_record['status']} "
            f"(model={audit_record['model']}, thinking={audit_record['thinking']}, "
            f"duration_ms={audit_record['duration_ms']})",
        )
        await _report_progress(ctx, 1, 1)


def main() -> None:
    """Run the FastMCP server over stdio transport."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
