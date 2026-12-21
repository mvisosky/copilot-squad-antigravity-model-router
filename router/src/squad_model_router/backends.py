"""Unified Agent Client Protocol (ACP) execution backend (`agy acp --stdio`)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from squad_model_router import __version__
from squad_model_router.config import ResolvedRoute
from squad_model_router.mcp_discovery import discover_mcp_servers, to_acp_mcp_servers
from squad_model_router.policy import evaluate_permission

_SUBPROCESS_STREAM_LIMIT = 10 * 1024 * 1024  # 10 MB for large JSON-RPC lines


class _IdleTimeoutError(TimeoutError):
    """Raised when ``agy acp`` produces no stdout JSON-RPC frames within ``idle_timeout_seconds``."""


@dataclass(frozen=True)
class RunResult:
    """Uniform output envelope returned by the ACP backend."""

    output: str
    conversation_id: str | None = None
    usage: dict[str, Any] | None = None
    stderr: str = ""
    duration_ms: int = 0
    exit_code: int = 0
    permission_denials: int = 0
    conversation_cleaned: bool = False


def _pick_permission_option(options: Any, *, allow: bool) -> str:
    if isinstance(options, list):
        target_token = "allow" if allow else "reject"
        for opt in options:
            if not isinstance(opt, dict):
                continue
            kind = str(opt.get("kind") or "").lower()
            opt_id = opt.get("optionId")
            if target_token in kind and opt_id:
                return str(opt_id)
        for opt in options:
            if not isinstance(opt, dict):
                continue
            opt_id = str(opt.get("optionId") or "")
            if allow and "allow" in opt_id.lower():
                return opt_id
            if not allow and ("deny" in opt_id.lower() or "reject" in opt_id.lower()):
                return opt_id
    return "allow" if allow else "deny"


def _write_log_line(log_fh: Any, payload: dict[str, Any]) -> None:
    if log_fh is None:
        return
    try:
        log_fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        log_fh.flush()
    except OSError:
        pass


async def _terminate_process(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        proc.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            return
        await proc.wait()


async def cleanup_conversation(
    agy_bin: str,
    session_id: str,
    timeout_seconds: float = 15.0,
) -> bool:
    """Best-effort delete of an ephemeral ACP conversation via ``agy conversations clean``."""
    try:
        proc = await asyncio.create_subprocess_exec(
            agy_bin,
            "conversations",
            "clean",
            "--yes",
            session_id,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            await _terminate_process(proc)
            return False
        return proc.returncode == 0
    except OSError:
        return False


def _shield_scope() -> Any:
    """Return an ``anyio.CancelScope(shield=True)`` when available, else a no-op context."""
    try:
        import anyio

        return anyio.CancelScope(shield=True)
    except ImportError:
        return nullcontext()


async def run_via_acp(
    route: ResolvedRoute,
    prompt: str,
    workspace_dir: Path,
    repo_root: Path,
    *,
    on_event: Callable[[str], Awaitable[None]] | None = None,
    stream_log_path: Path | None = None,
    agy_bin_override: str | None = None,
    state_out: dict[str, Any] | None = None,
) -> RunResult:
    """Execute a Squad specialist via an ephemeral ``agy acp --stdio`` subprocess."""
    agy_bin = agy_bin_override or shutil.which("agy")
    if not agy_bin:
        raise RuntimeError(
            "Antigravity CLI ('agy') was not found on PATH. "
            "Install it or rebuild inside the Dev Container."
        )

    cmd = [agy_bin, "acp", "--stdio", "--include-default-customizations=false"]
    if route.acp_sandbox:
        cmd.append("--sandbox")

    try:
        current_depth = int(os.environ.get("SQUAD_ROUTER_DEPTH", "0") or 0)
    except ValueError:
        current_depth = 0

    child_env = {
        **os.environ,
        "SQUAD_SUBAGENT_ACTIVE": "1",
        "SQUAD_ROUTER_DEPTH": str(current_depth + 1),
    }

    acp_mcp_servers = to_acp_mcp_servers(discover_mcp_servers(repo_root))

    log_fh = None
    if stream_log_path is not None:
        stream_log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = stream_log_path.open("a", encoding="utf-8", newline="\n")

    start = time.monotonic()
    proc: asyncio.subprocess.Process | None = None
    stderr_task: asyncio.Task[bytes] | None = None
    session_id: str | None = None
    usage: dict[str, Any] | None = None
    output_chunks: list[str] = []
    seen_tool_states: set[tuple[str, str]] = set()
    permission_denials = 0
    stderr_text = ""
    run_succeeded = False
    conversation_cleaned = False

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(workspace_dir),
            env=child_env,
            limit=_SUBPROCESS_STREAM_LIMIT,
        )
        assert proc.stdin is not None
        assert proc.stdout is not None
        assert proc.stderr is not None

        stderr_task = asyncio.create_task(proc.stderr.read())
        next_req_id = 0

        async def send(obj: dict[str, Any]) -> None:
            assert proc is not None and proc.stdin is not None
            proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            await proc.stdin.drain()

        async def _send_cancel() -> None:
            if session_id is None:
                return
            try:
                with _shield_scope():
                    await asyncio.wait_for(
                        send(
                            {
                                "jsonrpc": "2.0",
                                "method": "session/cancel",
                                "params": {"sessionId": session_id},
                            }
                        ),
                        timeout=2.0,
                    )
            except (asyncio.TimeoutError, OSError, BaseException):  # noqa: BLE001
                pass

        async def request(method: str, params: dict[str, Any]) -> dict[str, Any]:
            nonlocal next_req_id, permission_denials
            next_req_id += 1
            req_id = next_req_id
            await send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})

            while True:
                if route.idle_timeout_seconds is not None:
                    try:
                        raw_bytes = await asyncio.wait_for(
                            proc.stdout.readline(),  # type: ignore[union-attr]
                            timeout=route.idle_timeout_seconds,
                        )
                    except asyncio.TimeoutError as exc:
                        raise _IdleTimeoutError(
                            f"agy acp produced no output for {route.idle_timeout_seconds}s "
                            f"(idle timeout) while waiting for '{method}' "
                            f"(member='{route.member}')."
                        ) from exc
                else:
                    raw_bytes = await proc.stdout.readline()  # type: ignore[union-attr]
                if not raw_bytes:
                    raise RuntimeError(
                        f"agy acp closed stdout unexpectedly while waiting for '{method}' "
                        f"(member='{route.member}')."
                    )
                line = raw_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue

                _write_log_line(log_fh, msg)

                # Server -> client JSON-RPC request
                if "method" in msg and "id" in msg:
                    srv_method = msg.get("method")
                    srv_id = msg.get("id")
                    if srv_method == "session/request_permission":
                        srv_params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                        tool_call = (
                            srv_params.get("toolCall")
                            if isinstance(srv_params.get("toolCall"), dict)
                            else {}
                        )
                        decision = evaluate_permission(
                            tool_call, route.permissions, workspace_dir, repo_root
                        )
                        if not decision.allow:
                            permission_denials += 1
                            if state_out is not None:
                                state_out["permission_denials"] = permission_denials
                        option_id = _pick_permission_option(
                            srv_params.get("options"), allow=decision.allow
                        )
                        tool_label = str(
                            tool_call.get("name") or tool_call.get("title") or "unknown"
                        )
                        _write_log_line(
                            log_fh,
                            {
                                "_router_event": "permission",
                                "tool": tool_label,
                                "allow": decision.allow,
                                "reason": decision.reason,
                                "option_id": option_id,
                            },
                        )
                        if on_event is not None:
                            verdict = "allow" if decision.allow else "deny"
                            await on_event(
                                f"permission {verdict} {tool_label} ({decision.reason})"
                            )
                        await send(
                            {
                                "jsonrpc": "2.0",
                                "id": srv_id,
                                "result": {
                                    "outcome": {
                                        "outcome": "selected",
                                        "optionId": option_id,
                                    }
                                },
                            }
                        )
                    else:
                        await send(
                            {
                                "jsonrpc": "2.0",
                                "id": srv_id,
                                "error": {
                                    "code": -32601,
                                    "message": f"Method not found: {srv_method}",
                                },
                            }
                        )
                    continue

                # Streaming notifications
                if msg.get("method") == "session/update":
                    params_obj = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                    upd = params_obj.get("update") if isinstance(params_obj.get("update"), dict) else {}
                    upd_type = str(upd.get("sessionUpdate") or "")
                    if upd_type == "agent_message_chunk":
                        content = upd.get("content") if isinstance(upd.get("content"), dict) else {}
                        if content.get("type") == "text" and isinstance(content.get("text"), str):
                            output_chunks.append(content["text"])
                    elif upd_type in {"tool_call", "tool_call_update"}:
                        tc_id = str(upd.get("toolCallId") or "")
                        tc_status = str(upd.get("status") or "")
                        tc_key = (tc_id, tc_status)
                        if tc_id and tc_status and tc_key not in seen_tool_states:
                            seen_tool_states.add(tc_key)
                            tc_name = str(upd.get("name") or upd.get("title") or "tool")
                            if on_event is not None:
                                await on_event(f"tool [{tc_name}] {tc_status}")
                    continue

                # Response to our request
                if msg.get("id") == req_id:
                    if "error" in msg and msg["error"] is not None:
                        raise RuntimeError(
                            f"agy acp error in '{method}' for member '{route.member}': {msg['error']}"
                        )
                    res = msg.get("result")
                    return res if isinstance(res, dict) else {}

        async def _execute_session() -> None:
            nonlocal session_id, usage
            await request(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {},
                    "clientInfo": {"name": "squad-model-router", "version": __version__},
                },
            )
            new_res = await request(
                "session/new",
                {
                    "cwd": str(workspace_dir),
                    "mcpServers": acp_mcp_servers,
                },
            )
            raw_sid = new_res.get("sessionId")
            if not raw_sid:
                raise RuntimeError(
                    f"agy acp session/new did not return sessionId for member '{route.member}'."
                )
            session_id = str(raw_sid)
            if state_out is not None:
                state_out["conversation_id"] = session_id

            await request(
                "session/set_config_option",
                {"sessionId": session_id, "configId": "model", "value": route.model},
            )
            await request(
                "session/set_config_option",
                {
                    "sessionId": session_id,
                    "configId": "thought_level",
                    "value": route.thinking.lower(),
                },
            )
            await request(
                "session/set_config_option",
                {"sessionId": session_id, "configId": "mode", "value": "default"},
            )

            if on_event is not None:
                await on_event(
                    f"session {session_id} model={route.model} thinking={route.thinking} "
                    f"permission_mode={route.permissions.mode}"
                )

            prompt_res = await request(
                "session/prompt",
                {
                    "sessionId": session_id,
                    "prompt": [{"type": "text", "text": prompt}],
                },
            )
            if isinstance(prompt_res.get("usage"), dict):
                usage = prompt_res["usage"]
            stop_reason = prompt_res.get("stopReason") or "end_turn"
            if on_event is not None:
                await on_event(
                    f"result stopReason={stop_reason} permission_denials={permission_denials}"
                )
            nonlocal run_succeeded
            run_succeeded = True

        try:
            await asyncio.wait_for(_execute_session(), timeout=route.timeout_seconds)
        except _IdleTimeoutError:
            await _send_cancel()
            with _shield_scope():
                await _terminate_process(proc)
            raise
        except asyncio.TimeoutError as exc:
            await _send_cancel()
            with _shield_scope():
                await _terminate_process(proc)
            raise TimeoutError(
                f"agy acp timed out after {route.timeout_seconds}s for member '{route.member}'."
            ) from exc
        except asyncio.CancelledError:
            await _send_cancel()
            raise
    finally:
        with _shield_scope():
            if proc is not None:
                await _terminate_process(proc)
            if stderr_task is not None:
                try:
                    stderr_bytes = await asyncio.wait_for(stderr_task, timeout=2)
                    stderr_text = stderr_bytes.decode("utf-8", errors="replace")
                except (asyncio.TimeoutError, asyncio.CancelledError, OSError):
                    stderr_task.cancel()
            if log_fh is not None:
                log_fh.close()

            should_clean = session_id is not None and (
                route.cleanup_conversations == "always"
                or (route.cleanup_conversations == "on_success" and run_succeeded)
            )
            if should_clean and session_id is not None:
                conversation_cleaned = await cleanup_conversation(agy_bin, session_id)
                if on_event is not None:
                    status_word = "ok" if conversation_cleaned else "failed"
                    await on_event(f"cleanup conversation {session_id} {status_word}")

            if state_out is not None:
                state_out["duration_ms"] = int((time.monotonic() - start) * 1000)
                state_out["conversation_cleaned"] = conversation_cleaned

    duration_ms = int((time.monotonic() - start) * 1000)
    return RunResult(
        output="".join(output_chunks).strip(),
        conversation_id=session_id,
        usage=usage,
        stderr=stderr_text,
        duration_ms=duration_ms,
        exit_code=0,
        permission_denials=permission_denials,
        conversation_cleaned=conversation_cleaned,
    )
