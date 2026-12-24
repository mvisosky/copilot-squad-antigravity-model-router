"""FastMCP stdio server exposing `run_squad_agent`, `wait_squad_agent`, and `cancel_squad_agent`."""

from __future__ import annotations

import asyncio
import os
import sys
import time
import uuid
from collections import deque
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations

from squad_model_router.audit import append_audit_record
from squad_model_router.backends import RunResult, run_via_acp
from squad_model_router.config import (
    ResolvedRoute,
    find_repo_root,
    load_routing_config,
    resolve_route,
)
from squad_model_router.prompt import assemble_prompt

mcp = FastMCP("squad-model-router")

_COMPLETED_JOB_TTL_SECONDS = 600.0
_HEARTBEAT_INTERVAL_SECONDS = 15.0


@dataclass
class _JobState:
    """In-memory state for a running or recently finished specialist ACP session."""

    run_id: str
    repo_root: Path
    route: ResolvedRoute
    stream_log_rel: str | None
    started_monotonic: float
    task: asyncio.Task[RunResult]
    recent_events: deque[str] = field(default_factory=lambda: deque(maxlen=15))
    wait_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    active_ctx: Context | None = None
    progress_tick: int = 0
    state_out: dict[str, Any] = field(default_factory=dict)
    finished_at: float | None = None
    final_text: str | None = None
    final_error: BaseException | None = None


_JOBS: dict[str, _JobState] = {}


def _shield_scope() -> Any:
    """Return an ``anyio.CancelScope(shield=True)`` when available, else a no-op context."""
    try:
        import anyio

        return anyio.CancelScope(shield=True)
    except ImportError:
        return nullcontext()


def _prune_stale_jobs() -> None:
    """Remove completed jobs older than ``_COMPLETED_JOB_TTL_SECONDS``."""
    now = time.monotonic()
    stale_ids = [
        run_id
        for run_id, job in _JOBS.items()
        if job.finished_at is not None and (now - job.finished_at) > _COMPLETED_JOB_TTL_SECONDS
    ]
    for run_id in stale_ids:
        _JOBS.pop(run_id, None)


def _file_uri_to_path(uri: str) -> Path | None:
    """Convert a ``file://`` URI to a local ``Path``, or return None for other schemes."""
    parsed = urlparse(str(uri))
    if parsed.scheme.lower() != "file":
        return None
    raw_path = unquote(parsed.path)
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        raw_path = f"//{parsed.netloc}{raw_path}"
    elif (
        len(raw_path) >= 3
        and raw_path[0] == "/"
        and raw_path[2] == ":"
        and raw_path[1].isalpha()
    ):
        raw_path = raw_path[1:]
    return Path(raw_path) if raw_path else None


def _is_within_plugin_root(path: Path) -> bool:
    """Return True if ``path`` is equal to or nested inside ``$PLUGIN_ROOT``."""
    plugin_root_raw = os.environ.get("PLUGIN_ROOT", "").strip()
    if not plugin_root_raw:
        return False
    try:
        resolved = path.resolve()
        plugin_root = Path(plugin_root_raw).resolve()
    except OSError:
        return False
    return resolved == plugin_root or plugin_root in resolved.parents


async def _list_mcp_root_paths(ctx: Context | None) -> list[Path]:
    """Query MCP client workspace roots when available, returning existing directories."""
    if ctx is None:
        return []
    session = getattr(ctx, "session", None)
    list_roots = getattr(session, "list_roots", None)
    if not callable(list_roots):
        return []
    try:
        result = await asyncio.wait_for(list_roots(), timeout=3.0)
    except Exception:  # noqa: BLE001
        return []

    paths: list[Path] = []
    for root in getattr(result, "roots", None) or ():
        uri = getattr(root, "uri", None)
        if uri is None:
            continue
        candidate = _file_uri_to_path(str(uri))
        if candidate is None:
            continue
        try:
            if candidate.is_dir():
                paths.append(candidate.resolve())
        except OSError:
            continue
    return paths


async def _resolve_workspace_and_repo_root(
    workspace_dir: str | None,
    ctx: Context | None,
) -> tuple[Path, Path]:
    """Resolve ``(workspace_dir, repo_root)``, consulting MCP client roots when needed."""
    if workspace_dir and workspace_dir.strip():
        resolved = Path(workspace_dir).resolve()
        return resolved, find_repo_root(resolved)

    cwd = Path.cwd().resolve()
    cwd_repo = find_repo_root(cwd)
    in_plugin_root = _is_within_plugin_root(cwd)
    if (cwd_repo / ".squad" / "routing.json").is_file() and not in_plugin_root:
        return cwd, cwd_repo

    root_paths = await _list_mcp_root_paths(ctx)
    if root_paths:
        # First pass: prefer a client root whose repo has .squad/routing.json
        for root_path in root_paths:
            candidate_repo = find_repo_root(root_path)
            if (candidate_repo / ".squad" / "routing.json").is_file():
                return root_path, candidate_repo
        # Second pass: prefer a client root with .squad/ or .git
        for root_path in root_paths:
            candidate_repo = find_repo_root(root_path)
            if (candidate_repo / ".squad").is_dir() or (candidate_repo / ".git").exists():
                return root_path, candidate_repo
        if in_plugin_root:
            return root_paths[0], find_repo_root(root_paths[0])

    return cwd, cwd_repo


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
    permission_mode: str = "policy",
    permission_denials: int = 0,
    clamped_from: str | None = None,
    used_fallback: bool = False,
) -> str:
    parts = [
        "squad-model-router",
        f"member={member}",
        f"backend={backend}",
        f"model={model}",
        f"thinking={thinking}",
        f"permission_mode={permission_mode}",
    ]
    if permission_denials > 0:
        parts.append(f"denials={permission_denials}")
    if clamped_from:
        parts.append(f"clamped_from={clamped_from}")
    if used_fallback:
        parts.append("fallback=default")
    return "[" + " | ".join(parts) + "]"


def _format_completed_response(route: ResolvedRoute, result: RunResult) -> str:
    header = _format_header(
        member=route.member,
        backend=route.backend,
        model=route.model,
        thinking=route.thinking,
        permission_mode=route.permissions.mode,
        permission_denials=result.permission_denials,
        clamped_from=route.clamped_from,
        used_fallback=route.used_fallback,
    )
    if route.clamped_from:
        header += (
            f"\n_Note: thinking level was clamped from `{route.clamped_from}` "
            f"to `{route.thinking}` for `{route.model}`._"
        )
    return f"{header}\n\n{result.output}"


def _format_running_response(job: _JobState) -> str:
    elapsed_s = int(time.monotonic() - job.started_monotonic)
    route = job.route
    idle_label = (
        f"{route.idle_timeout_seconds}s"
        if route.idle_timeout_seconds is not None
        else "disabled"
    )
    header = (
        f"[squad-model-router | status=running | run_id={job.run_id} | "
        f"member={route.member} | backend={route.backend} | model={route.model} | "
        f"thinking={route.thinking} | elapsed_s={elapsed_s} | "
        f"timeout_s={route.timeout_seconds} | idle_timeout_s={idle_label}]"
    )
    lines = [
        header,
        "",
        (
            f"Specialist `{route.member}` is still actively running (this is NOT an error "
            "or timeout — this call returned early before the host's 180s MCP tool-call limit)."
        ),
        (
            f"Call `wait_squad_agent(run_id=\"{job.run_id}\")` immediately to continue waiting "
            f"for the final result (overall timeout: {route.timeout_seconds}s, idle timeout: {idle_label})."
        ),
        (
            f"If the specialist appears stalled or is no longer needed, call "
            f"`cancel_squad_agent(run_id=\"{job.run_id}\")` to stop it immediately."
        ),
    ]
    if job.stream_log_rel:
        lines.append(f"Live stream log: `{job.stream_log_rel}`")
    recent = list(job.recent_events)[-10:]
    if recent:
        lines.append("")
        lines.append("Recent activity:")
        lines.extend(f"- {entry}" for entry in recent)
    return "\n".join(lines)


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


async def _report_progress(
    ctx: Context | None, progress: float, total: float | None = None
) -> None:
    """Emit FastMCP progress notification when a client context is available."""
    if ctx is not None:
        try:
            await ctx.report_progress(progress, total)
        except Exception:  # noqa: BLE001
            pass


def _resolve_wait_slice(wait_seconds: int | None, default_slice: int) -> int:
    if wait_seconds is None:
        return default_slice
    if isinstance(wait_seconds, bool) or not isinstance(wait_seconds, int) or wait_seconds < 1:
        raise ValueError("wait_seconds must be a positive integer (>= 1).")
    return wait_seconds


def _start_job(
    *,
    run_id: str,
    repo_root: Path,
    resolved_workspace: Path,
    route: ResolvedRoute,
    prompt: str,
    stream_log_rel: str | None,
    stream_log_path: Path | None,
    audit_record: dict[str, Any],
) -> _JobState:
    started_monotonic = time.monotonic()

    placeholder_holder: dict[str, _JobState] = {}

    async def _runner() -> RunResult:
        job = placeholder_holder["job"]
        try:

            async def _on_stream_event(summary: str) -> None:
                elapsed = int(time.monotonic() - job.started_monotonic)
                job.recent_events.append(f"[+{elapsed}s] {summary}")
                ctx = job.active_ctx
                await _emit_log(ctx, f"{route.member} run_id={run_id} {summary}")
                if ctx is not None:
                    job.progress_tick += 1
                    await _report_progress(ctx, float(job.progress_tick), None)

            result = await run_via_acp(
                route,
                prompt,
                resolved_workspace,
                repo_root,
                on_event=_on_stream_event,
                stream_log_path=stream_log_path,
                state_out=job.state_out,
            )

            audit_record.update(
                {
                    "status": "ok",
                    "duration_ms": result.duration_ms,
                    "conversation_id": result.conversation_id,
                    "conversation_cleaned": result.conversation_cleaned,
                    "usage": result.usage,
                    "permission_denials": result.permission_denials,
                }
            )
            job.final_text = _format_completed_response(route, result)
            return result
        except asyncio.CancelledError as exc:
            audit_record["status"] = "cancelled"
            audit_record["error"] = "Cancelled before completion."
            audit_record["duration_ms"] = int(
                job.state_out.get(
                    "duration_ms", (time.monotonic() - job.started_monotonic) * 1000
                )
            )
            if "conversation_id" in job.state_out:
                audit_record["conversation_id"] = job.state_out["conversation_id"]
            if "conversation_cleaned" in job.state_out:
                audit_record["conversation_cleaned"] = job.state_out["conversation_cleaned"]
            if "permission_denials" in job.state_out:
                audit_record["permission_denials"] = job.state_out["permission_denials"]
            job.final_error = exc
            raise
        except TimeoutError as exc:
            audit_record["status"] = "timeout"
            audit_record["error"] = str(exc)
            audit_record["duration_ms"] = int(
                job.state_out.get(
                    "duration_ms", (time.monotonic() - job.started_monotonic) * 1000
                )
            )
            if "conversation_id" in job.state_out:
                audit_record["conversation_id"] = job.state_out["conversation_id"]
            if "conversation_cleaned" in job.state_out:
                audit_record["conversation_cleaned"] = job.state_out["conversation_cleaned"]
            if "permission_denials" in job.state_out:
                audit_record["permission_denials"] = job.state_out["permission_denials"]
            job.final_error = exc
            raise
        except Exception as exc:  # noqa: BLE001
            audit_record["status"] = "error"
            audit_record["error"] = str(exc)
            audit_record["duration_ms"] = int(
                job.state_out.get(
                    "duration_ms", (time.monotonic() - job.started_monotonic) * 1000
                )
            )
            if "conversation_id" in job.state_out:
                audit_record["conversation_id"] = job.state_out["conversation_id"]
            if "conversation_cleaned" in job.state_out:
                audit_record["conversation_cleaned"] = job.state_out["conversation_cleaned"]
            if "permission_denials" in job.state_out:
                audit_record["permission_denials"] = job.state_out["permission_denials"]
            job.final_error = exc
            raise
        finally:
            with _shield_scope():
                try:
                    await append_audit_record(repo_root, audit_record)
                except OSError:
                    pass
                await _emit_log(
                    job.active_ctx,
                    f"Finished {audit_record['member']} run_id={run_id} "
                    f"status={audit_record['status']} duration_ms={audit_record['duration_ms']} "
                    f"permission_denials={audit_record['permission_denials']}",
                )
                job.finished_at = time.monotonic()

    task = asyncio.create_task(_runner(), name=f"squad-agent-{run_id}-{route.member}")
    job = _JobState(
        run_id=run_id,
        repo_root=repo_root,
        route=route,
        stream_log_rel=stream_log_rel,
        started_monotonic=started_monotonic,
        task=task,
    )
    placeholder_holder["job"] = job
    _JOBS[run_id] = job
    return job


async def _await_job_slice(
    job: _JobState,
    ctx: Context | None,
    slice_seconds: float,
    heartbeat_interval: float = _HEARTBEAT_INTERVAL_SECONDS,
) -> str:
    async with job.wait_lock:
        if job.task.done():
            _JOBS.pop(job.run_id, None)
            if job.final_error is not None:
                raise job.final_error
            if job.final_text is not None:
                return job.final_text
            return _format_completed_response(job.route, job.task.result())

        job.active_ctx = ctx
        try:
            deadline = time.monotonic() + slice_seconds
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                step = min(heartbeat_interval, remaining)
                done, _ = await asyncio.wait({job.task}, timeout=step)
                if job.task in done:
                    break
                elapsed_s = int(time.monotonic() - job.started_monotonic)
                job.progress_tick += 1
                await _report_progress(ctx, float(job.progress_tick), None)
                await _emit_log(
                    ctx,
                    f"{job.route.member} run_id={job.run_id} heartbeat "
                    f"elapsed={elapsed_s}s/{job.route.timeout_seconds}s",
                )
        except asyncio.CancelledError:
            if not job.task.done():
                job.task.cancel()
                with _shield_scope():
                    try:
                        await asyncio.wait({job.task}, timeout=15.0)
                    except Exception:  # noqa: BLE001
                        pass
            _JOBS.pop(job.run_id, None)
            raise
        finally:
            job.active_ctx = None

        if job.task.done():
            _JOBS.pop(job.run_id, None)
            await _report_progress(
                ctx, float(job.progress_tick + 1), float(job.progress_tick + 1)
            )
            if job.final_error is not None:
                raise job.final_error
            if job.final_text is not None:
                return job.final_text
            return _format_completed_response(job.route, job.task.result())

        return _format_running_response(job)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=True,
    )
)
async def run_squad_agent(
    member: str,
    task: str,
    decisions: str | None = None,
    workspace_dir: str | None = None,
    model_override: str | None = None,
    thinking_override: str | None = None,
    wait_seconds: int | None = None,
    ctx: Context | None = None,
) -> str:
    """Dispatch a Squad specialist on its hard-pinned Gemini model and thinking level via ACP.

    If the specialist is still running after ``mcp_wait_slice_seconds`` (default 120s, safely
    below Antigravity's 180s MCP tool-call ceiling), this tool keeps the subprocess alive and
    returns ``status=running`` with a ``run_id``. Call ``wait_squad_agent(run_id)`` immediately
    to continue waiting until the specialist completes or reaches ``timeout_seconds``.

    Args:
        member: Squad cast member name (e.g. "architect", "backend", "devops", "qa", "scribe").
        task: Detailed specialist assignment with deliverables, exclusions, and file scope.
        decisions: Optional task-specific decisions to inline alongside `.squad/decisions.md`.
        workspace_dir: Absolute path to the repository root (strongly recommended on every call;
            falls back to MCP client workspace roots or current working directory).
        model_override: Optional per-call model slug override.
        thinking_override: Optional per-call thinking level override (LOW, MEDIUM, HIGH, XHIGH).
        wait_seconds: Optional per-call wait slice override in seconds (defaults to routing config).
    """
    _prune_stale_jobs()
    run_id = uuid.uuid4().hex[:12]
    resolved_workspace, repo_root = await _resolve_workspace_and_repo_root(workspace_dir, ctx)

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
                    "permission_mode": None,
                    "permission_denials": 0,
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
        "backend": "acp",
        "permission_mode": None,
        "permission_denials": 0,
        "stream_log": None,
        "member": member.strip().lower(),
        "model": None,
        "thinking": None,
        "clamped_from": None,
        "used_fallback": False,
        "status": "error",
        "duration_ms": 0,
        "conversation_id": None,
        "conversation_cleaned": False,
        "usage": None,
    }

    try:
        try:
            config = load_routing_config(repo_root)
        except FileNotFoundError as exc:
            if not (workspace_dir and workspace_dir.strip()):
                if _is_within_plugin_root(resolved_workspace):
                    raise FileNotFoundError(
                        f"Squad routing config not found: current working directory "
                        f"({resolved_workspace}) is inside PLUGIN_ROOT. "
                        'Pass workspace_dir="<absolute path to your repository root>" '
                        "to run_squad_agent."
                    ) from exc
                raise FileNotFoundError(
                    f"{exc} If this MCP server was launched outside your project directory, "
                    'pass workspace_dir="<absolute path to your repository root>".'
                ) from exc
            raise
        route = resolve_route(
            config,
            member,
            model_override=model_override,
            thinking_override=thinking_override,
        )
        effective_wait = _resolve_wait_slice(wait_seconds, route.mcp_wait_slice_seconds)

        if route.stream_logs:
            stream_log_rel: str | None = f".squad/logs/runs/{run_id}-{route.member}.jsonl"
            stream_log_path: Path | None = (
                repo_root / ".squad" / "logs" / "runs" / f"{run_id}-{route.member}.jsonl"
            )
        else:
            stream_log_rel = None
            stream_log_path = None

        audit_record.update(
            {
                "backend": route.backend,
                "permission_mode": route.permissions.mode,
                "permission_denials": 0,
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
    except Exception as exc:  # noqa: BLE001
        audit_record["error"] = str(exc)
        if (repo_root / ".squad" / "routing.json").is_file():
            try:
                await append_audit_record(repo_root, audit_record)
            except OSError:
                pass
        raise

    try:
        await append_audit_record(
            repo_root,
            {
                "event": "started",
                "run_id": run_id,
                "backend": route.backend,
                "permission_mode": route.permissions.mode,
                "permission_denials": 0,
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
        f"(model={route.model}, thinking={route.thinking}, "
        f"permission_mode={route.permissions.mode}{clamp_suffix}, "
        f"wait_slice={effective_wait}s, timeout={route.timeout_seconds}s)",
    )
    await _report_progress(ctx, 0.0, None)

    job = _start_job(
        run_id=run_id,
        repo_root=repo_root,
        resolved_workspace=resolved_workspace,
        route=route,
        prompt=prompt,
        stream_log_rel=stream_log_rel,
        stream_log_path=stream_log_path,
        audit_record=audit_record,
    )
    return await _await_job_slice(job, ctx, float(effective_wait))


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
async def wait_squad_agent(
    run_id: str,
    wait_seconds: int | None = None,
    ctx: Context | None = None,
) -> str:
    """Continue waiting for an in-progress Squad specialist started by ``run_squad_agent``.

    Args:
        run_id: The ``run_id`` returned by ``run_squad_agent`` (or a previous ``wait_squad_agent``).
        wait_seconds: Optional per-call wait slice override in seconds (defaults to routing config).
    """
    _prune_stale_jobs()

    if is_recursion_blocked():
        return (
            "ERROR: Nested subagent dispatch blocked "
            "(SQUAD_SUBAGENT_ACTIVE=1). Complete the assigned task directly "
            "without calling wait_squad_agent."
        )

    clean_id = run_id.strip()
    job = _JOBS.get(clean_id)
    if job is None:
        active = ", ".join(sorted(_JOBS.keys())) if _JOBS else "none"
        return (
            f"ERROR: Unknown or expired run_id '{clean_id}'. "
            f"Active run_ids: {active}."
        )

    effective_wait = _resolve_wait_slice(wait_seconds, job.route.mcp_wait_slice_seconds)
    return await _await_job_slice(job, ctx, float(effective_wait))


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=True,
        openWorldHint=False,
    )
)
async def cancel_squad_agent(
    run_id: str,
    ctx: Context | None = None,
) -> str:
    """Cancel an in-progress Squad specialist started by ``run_squad_agent``.

    Terminates the underlying ``agy acp`` subprocess, runs conversation cleanup
    according to ``cleanup_conversations``, and records ``"status": "cancelled"``
    in ``.squad/logs/routing-audit.jsonl``.

    Args:
        run_id: The ``run_id`` returned by ``run_squad_agent`` or ``wait_squad_agent``.
    """
    _prune_stale_jobs()

    if is_recursion_blocked():
        return (
            "ERROR: Nested subagent dispatch blocked "
            "(SQUAD_SUBAGENT_ACTIVE=1). Complete the assigned task directly "
            "without calling cancel_squad_agent."
        )

    clean_id = run_id.strip()
    job = _JOBS.get(clean_id)
    if job is None:
        active = ", ".join(sorted(_JOBS.keys())) if _JOBS else "none"
        return (
            f"ERROR: Unknown or expired run_id '{clean_id}'. "
            f"Active run_ids: {active}."
        )

    if job.task.done():
        _JOBS.pop(clean_id, None)
        return (
            f"[squad-model-router | status=already_finished | run_id={clean_id} | "
            f"member={job.route.member}]\n\n"
            f"Specialist `{job.route.member}` (`run_id={clean_id}`) had already finished "
            "and was removed from active jobs."
        )

    job.task.cancel()
    with _shield_scope():
        try:
            await asyncio.wait({job.task}, timeout=15.0)
        except Exception:  # noqa: BLE001
            pass

    _JOBS.pop(clean_id, None)
    cleaned = bool(job.state_out.get("conversation_cleaned", False))
    elapsed_s = int(time.monotonic() - job.started_monotonic)
    await _emit_log(
        ctx,
        f"Cancelled {job.route.member} run_id={clean_id} "
        f"elapsed={elapsed_s}s conversation_cleaned={cleaned}",
    )
    return (
        f"[squad-model-router | status=cancelled | run_id={clean_id} | "
        f"member={job.route.member} | elapsed_s={elapsed_s} | "
        f"conversation_cleaned={cleaned}]\n\n"
        f"Cancelled specialist `{job.route.member}` (`run_id={clean_id}`)."
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
