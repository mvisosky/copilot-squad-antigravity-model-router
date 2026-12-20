"""Async execution backends for Squad specialists (`cli` and optional `sdk`)."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import shutil
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from squad_model_router.config import ResolvedRoute
from squad_model_router.mcp_discovery import McpServerSpec, discover_mcp_servers

_WINDOWS_MAX_PROMPT_CHARS = 24_000
_SUBPROCESS_STREAM_LIMIT = 10 * 1024 * 1024  # 10 MB for large init/result NDJSON lines


@dataclass(frozen=True)
class RunResult:
    """Uniform output envelope returned by both CLI and SDK backends."""

    output: str
    conversation_id: str | None = None
    usage: dict[str, Any] | None = None
    stderr: str = ""
    duration_ms: int = 0
    exit_code: int = 0


def _parse_cli_json_output(raw_stdout: str) -> tuple[str, str | None, dict[str, Any] | None]:
    stripped = raw_stdout.strip()
    if not stripped:
        return "", None, None

    try:
        envelope = json.loads(stripped)
    except json.JSONDecodeError:
        return stripped, None, None

    if not isinstance(envelope, dict):
        return stripped, None, None

    conversation_id = envelope.get("conversation_id") or envelope.get("conversationId")
    usage = envelope.get("usage") if isinstance(envelope.get("usage"), dict) else None
    for key in ("response", "text", "result", "output", "message"):
        if key in envelope and envelope[key] is not None:
            return str(envelope[key]), str(conversation_id) if conversation_id else None, usage

    return stripped, str(conversation_id) if conversation_id else None, usage


async def _consume_stream_json(
    proc: asyncio.subprocess.Process,
    *,
    on_event: Callable[[str], Awaitable[None]] | None = None,
    stream_log_path: Path | None = None,
) -> tuple[str, str | None, dict[str, Any] | None, str]:
    """Read `agy --output-format stream-json` NDJSON lines, log live, and collect final output."""
    assert proc.stdout is not None
    assert proc.stderr is not None

    log_fh = None
    if stream_log_path is not None:
        stream_log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = stream_log_path.open("a", encoding="utf-8", newline="\n")

    stderr_task = asyncio.create_task(proc.stderr.read())
    conversation_id: str | None = None
    usage: dict[str, Any] | None = None
    result_response: str | None = None
    text_deltas: list[str] = []
    raw_lines: list[str] = []
    seen_transitions: set[tuple[Any, str, str]] = set()

    try:
        while True:
            raw_bytes = await proc.stdout.readline()
            if not raw_bytes:
                break
            line = raw_bytes.decode("utf-8", errors="replace")
            if log_fh is not None:
                log_fh.write(line)
                log_fh.flush()

            stripped = line.strip()
            if not stripped:
                continue
            raw_lines.append(stripped)

            try:
                envelope = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if not isinstance(envelope, dict):
                continue

            event = envelope.get("event")
            if event == "init":
                init_conv = envelope.get("conversation_id")
                if init_conv:
                    conversation_id = str(init_conv)
                init_data = envelope.get("init") if isinstance(envelope.get("init"), dict) else {}
                model_name = init_data.get("model") or "unknown"
                if on_event is not None:
                    await on_event(
                        f"init model={model_name}"
                        + (f" conversation_id={conversation_id}" if conversation_id else "")
                    )
            elif event == "step_update":
                su = (
                    envelope.get("step_update")
                    if isinstance(envelope.get("step_update"), dict)
                    else {}
                )
                if su.get("conversation_id"):
                    conversation_id = str(su["conversation_id"])
                if isinstance(su.get("usage"), dict):
                    usage = su["usage"]
                step_type = str(su.get("step_type") or "")
                state = str(su.get("state") or "")
                step_index = su.get("step_index")
                delta = su.get("text_delta")
                if isinstance(delta, str) and (step_type == "agent_response" or delta):
                    text_deltas.append(delta)
                if step_type and step_type != "user_input":
                    key = (step_index, step_type, state)
                    if key not in seen_transitions:
                        seen_transitions.add(key)
                        duration = su.get("duration_seconds")
                        dur_suffix = (
                            f" ({duration:.2f}s)"
                            if state == "DONE" and isinstance(duration, (int, float))
                            else ""
                        )
                        if on_event is not None:
                            await on_event(
                                f"step {step_index} [{step_type}] {state}{dur_suffix}"
                            )
            elif event == "result":
                res = envelope.get("result") if isinstance(envelope.get("result"), dict) else {}
                if res.get("conversation_id"):
                    conversation_id = str(res["conversation_id"])
                if isinstance(res.get("usage"), dict):
                    usage = res["usage"]
                if res.get("response") is not None:
                    result_response = str(res["response"])
                status = res.get("status") or "unknown"
                num_turns = res.get("num_turns")
                if on_event is not None:
                    turns_suffix = f" turns={num_turns}" if num_turns is not None else ""
                    await on_event(f"result status={status}{turns_suffix}")

        stderr_bytes = await stderr_task
        await proc.wait()
    except BaseException:
        if not stderr_task.done():
            stderr_task.cancel()
        raise
    finally:
        if log_fh is not None:
            log_fh.close()

    stderr_text = stderr_bytes.decode("utf-8", errors="replace")
    if result_response is not None:
        output = result_response
    elif text_deltas:
        output = "".join(text_deltas)
    else:
        output = "\n".join(raw_lines)
    return output, conversation_id, usage, stderr_text


async def run_via_cli(
    route: ResolvedRoute,
    prompt: str,
    workspace_dir: Path,
    *,
    on_event: Callable[[str], Awaitable[None]] | None = None,
    stream_log_path: Path | None = None,
) -> RunResult:
    """Execute a Squad specialist via headless ``agy --print=<prompt>``."""
    agy_bin = shutil.which("agy")
    if not agy_bin:
        raise RuntimeError(
            "Antigravity CLI ('agy') was not found on PATH. "
            "Install it or rebuild inside the Dev Container."
        )

    scratch_prompt_file: Path | None = None
    cli_prompt = prompt
    if sys.platform == "win32" and len(prompt) > _WINDOWS_MAX_PROMPT_CHARS:
        scratch_dir = workspace_dir / ".squad" / ".scratch"
        scratch_dir.mkdir(parents=True, exist_ok=True)
        filename = f"prompt-{route.member}-{uuid.uuid4().hex[:12]}.md"
        scratch_prompt_file = scratch_dir / filename
        scratch_prompt_file.write_text(prompt, encoding="utf-8")
        cli_prompt = (
            f"Read and execute the full Squad specialist assignment stored at "
            f"`.squad/.scratch/{filename}`. Follow the charter, decisions, "
            f"and constraints strictly."
        )

    cmd = [
        agy_bin,
        "--model",
        route.model,
        "--effort",
        route.thinking.lower(),
        "--output-format",
        route.cli_output_format,
        "--dangerously-skip-permissions",
        f"--print={cli_prompt}",
    ]

    try:
        current_depth = int(os.environ.get("SQUAD_ROUTER_DEPTH", "0") or 0)
    except ValueError:
        current_depth = 0

    child_env = {
        **os.environ,
        "SQUAD_SUBAGENT_ACTIVE": "1",
        "SQUAD_ROUTER_DEPTH": str(current_depth + 1),
    }

    start = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(workspace_dir),
            env=child_env,
            limit=_SUBPROCESS_STREAM_LIMIT,
        )

        try:
            if route.cli_output_format == "stream-json":
                output, conversation_id, usage, stderr_text = await asyncio.wait_for(
                    _consume_stream_json(
                        proc,
                        on_event=on_event,
                        stream_log_path=stream_log_path,
                    ),
                    timeout=route.timeout_seconds,
                )
            else:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=route.timeout_seconds,
                )
                stdout_text = stdout_bytes.decode("utf-8", errors="replace")
                stderr_text = stderr_bytes.decode("utf-8", errors="replace")
                output, conversation_id, usage = _parse_cli_json_output(stdout_text)
        except asyncio.TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise TimeoutError(
                f"agy --print timed out after {route.timeout_seconds}s for member '{route.member}'."
            ) from exc
    finally:
        if scratch_prompt_file is not None:
            try:
                scratch_prompt_file.unlink(missing_ok=True)
            except OSError:
                pass

    duration_ms = int((time.monotonic() - start) * 1000)
    exit_code = proc.returncode or 0

    if exit_code != 0:
        err_excerpt = stderr_text.strip() or output.strip() or f"exit code {exit_code}"
        raise RuntimeError(
            f"agy --print exited with code {exit_code} for member '{route.member}': {err_excerpt}"
        )

    return RunResult(
        output=output,
        conversation_id=conversation_id,
        usage=usage,
        stderr=stderr_text,
        duration_ms=duration_ms,
        exit_code=exit_code,
    )


def _filter_supported_kwargs(callable_obj: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
    try:
        sig = inspect.signature(callable_obj)
    except (TypeError, ValueError):
        return kwargs
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return kwargs
    return {k: v for k, v in kwargs.items() if k in params}


def _to_sdk_mcp_servers(specs: list[McpServerSpec], sdk_mod: Any) -> list[Any]:
    stdio_cls = getattr(sdk_mod, "McpStdioServer", None)
    http_cls = getattr(sdk_mod, "McpStreamableHttpServer", None)
    servers: list[Any] = []

    for spec in specs:
        if spec.transport == "stdio" and stdio_cls is not None and spec.command:
            kwargs = _filter_supported_kwargs(
                stdio_cls,
                {
                    "name": spec.name,
                    "command": spec.command,
                    "args": list(spec.args),
                    "env": spec.env or None,
                    "cwd": spec.cwd,
                },
            )
            servers.append(stdio_cls(**{k: v for k, v in kwargs.items() if v is not None}))
        elif spec.transport == "http" and http_cls is not None and spec.url:
            kwargs = _filter_supported_kwargs(
                http_cls,
                {
                    "name": spec.name,
                    "url": spec.url,
                    "headers": spec.headers or None,
                },
            )
            servers.append(http_cls(**{k: v for k, v in kwargs.items() if v is not None}))
    return servers


async def run_via_sdk(
    route: ResolvedRoute,
    prompt: str,
    workspace_dir: Path,
    repo_root: Path,
) -> RunResult:
    """Execute a Squad specialist via the optional ``google-antigravity`` Python SDK."""
    try:
        import google.antigravity as ag_sdk
        from google.antigravity import (
            Agent,
            CapabilitiesConfig,
            GeminiAPIEndpoint,
            GeminiModelOptions,
            LocalAgentConfig,
            ModelTarget,
            ThinkingLevel,
        )
    except ImportError as exc:
        raise RuntimeError(
            "Optional 'google-antigravity' SDK is not installed. "
            "Run with `uvx --with google-antigravity --from <plugin>/router "
            "squad-model-router` or switch `.squad/routing.json` "
            "back to `\"backend\": \"cli\"`."
        ) from exc

    if route.thinking == "XHIGH":
        sdk_thinking = getattr(
            ThinkingLevel,
            "EXTRA_HIGH",
            getattr(ThinkingLevel, "EXTRA", ThinkingLevel.HIGH),
        )
    else:
        sdk_thinking = getattr(ThinkingLevel, route.thinking, ThinkingLevel.MEDIUM)

    use_vertex = (
        not bool(os.environ.get("GEMINI_API_KEY"))
        or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").strip() == "1"
    )

    discovered = discover_mcp_servers(repo_root)
    types_mod = getattr(ag_sdk, "types", ag_sdk)
    sdk_mcp_servers = _to_sdk_mcp_servers(discovered, types_mod)

    model_target = ModelTarget(
        name=route.model,
        endpoint=GeminiAPIEndpoint(
            options=GeminiModelOptions(thinking_level=sdk_thinking)
        ),
    )

    config_kwargs = _filter_supported_kwargs(
        LocalAgentConfig,
        {
            "model": model_target,
            "capabilities": CapabilitiesConfig(),
            "mcp_servers": sdk_mcp_servers,
            "working_directory": str(workspace_dir),
            "cwd": str(workspace_dir),
            "vertex": use_vertex,
        },
    )
    config = LocalAgentConfig(**config_kwargs)

    start = time.monotonic()
    chunks: list[str] = []
    usage: dict[str, Any] | None = None
    conversation_id: str | None = None

    async with Agent(config) as agent:
        response = await asyncio.wait_for(
            agent.chat(prompt),
            timeout=route.timeout_seconds,
        )
        if hasattr(response, "__aiter__"):
            async for token in response:
                chunks.append(str(token))
        else:
            chunks.append(str(response))

        conv_attr = getattr(response, "conversation_id", None)
        if conv_attr:
            conversation_id = str(conv_attr)
        usage_attr = getattr(response, "usage", None)
        if isinstance(usage_attr, dict):
            usage = usage_attr

    duration_ms = int((time.monotonic() - start) * 1000)
    return RunResult(
        output="".join(chunks).strip(),
        conversation_id=conversation_id,
        usage=usage,
        duration_ms=duration_ms,
        exit_code=0,
    )
