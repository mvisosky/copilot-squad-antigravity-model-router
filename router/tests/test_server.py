"""Tests for recursion guard, prompt assembly, concurrent execution, and live logging."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from squad_model_router.config import load_routing_config, resolve_route
from squad_model_router.prompt import assemble_prompt
from squad_model_router.server import is_recursion_blocked, run_squad_agent

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROUTING = PLUGIN_ROOT / "templates" / "routing.default.json"


def _setup_temp_squad_repo(tmp_path: Path) -> Path:
    squad_dir = tmp_path / ".squad"
    (squad_dir / "agents" / "backend").mkdir(parents=True)
    (squad_dir / "agents" / "qa").mkdir(parents=True)
    (squad_dir / "agents" / "ash").mkdir(parents=True)
    cfg = json.loads(DEFAULT_ROUTING.read_text(encoding="utf-8"))
    cfg["members"]["backend"] = {"model": "gemini-4-neon", "thinking": "HIGH"}
    cfg["members"]["qa"] = {"model": "gemini-helium", "thinking": "MEDIUM"}
    (squad_dir / "routing.json").write_text(
        json.dumps(cfg, indent=2) + "\n",
        encoding="utf-8",
    )
    (squad_dir / "decisions.md").write_text(
        "# Decisions\n\n### Use Clock.systemUTC()\n",
        encoding="utf-8",
    )
    (squad_dir / "agents" / "backend" / "charter.md").write_text(
        "# Backend Charter\nImplement Java services cleanly.\n",
        encoding="utf-8",
    )
    (squad_dir / "agents" / "qa" / "charter.md").write_text(
        "# QA Charter\nWrite deterministic tests.\n",
        encoding="utf-8",
    )
    (squad_dir / "agents" / "ash" / "charter.md").write_text(
        "# Ash Charter\nResearch domain questions.\n",
        encoding="utf-8",
    )
    return tmp_path


class _FakeContext:
    def __init__(self) -> None:
        self.infos: list[str] = []
        self.progress_calls: list[tuple[float, float]] = []

    async def info(self, message: str) -> None:
        self.infos.append(message)

    async def report_progress(self, progress: float, total: float | None = None) -> None:
        self.progress_calls.append((progress, total if total is not None else -1.0))


def test_assemble_prompt_inlines_charter_and_decisions(tmp_path: Path) -> None:
    repo = _setup_temp_squad_repo(tmp_path)
    route = resolve_route(load_routing_config(repo), "backend")
    prompt = assemble_prompt(
        repo_root=repo,
        workspace_dir=repo,
        route=route,
        task="Add GET /health endpoint",
        decisions="Return plain text OK",
    )
    assert "# Backend Charter" in prompt
    assert "Use Clock.systemUTC()" in prompt
    assert "Return plain text OK" in prompt
    assert "Add GET /health endpoint" in prompt
    assert "Do NOT call `run_squad_agent`" in prompt
    assert "gemini-4-neon" in prompt
    assert "HIGH" in prompt


async def test_recursion_guard_blocks_nested_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _setup_temp_squad_repo(tmp_path)
    monkeypatch.setenv("SQUAD_SUBAGENT_ACTIVE", "1")
    assert is_recursion_blocked() is True

    ctx = _FakeContext()
    result = await run_squad_agent(
        member="backend",
        task="Should never execute",
        workspace_dir=str(repo),
        ctx=ctx,  # type: ignore[arg-type]
    )
    assert "Nested subagent dispatch blocked" in result

    audit_path = repo / ".squad" / "logs" / "routing-audit.jsonl"
    lines = audit_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["event"] == "blocked"
    assert isinstance(entry["run_id"], str) and entry["run_id"]
    assert entry["status"] == "blocked_recursion"
    assert entry["member"] == "backend"

    captured = capsys.readouterr()
    assert "Blocked nested dispatch" in captured.err
    assert any("Blocked nested dispatch" in m for m in ctx.infos)


class _FakeStreamReader:
    def __init__(self, lines: list[bytes], delay: float = 0.0) -> None:
        self._lines = list(lines)
        self._delay = delay

    async def readline(self) -> bytes:
        if not self._lines:
            return b""
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        return self._lines.pop(0)

    async def read(self) -> bytes:
        data = b"".join(self._lines)
        self._lines.clear()
        return data


class _FakeProcess:
    def __init__(
        self,
        delay: float,
        response_text: str,
        conv_id: str,
        *,
        output_format: str = "stream-json",
    ) -> None:
        self._delay = delay
        self._response_text = response_text
        self._conv_id = conv_id
        self._output_format = output_format
        self.returncode = 0
        self.received_input = b""
        self.used_communicate = False

        ndjson_events = [
            {
                "event": "init",
                "conversation_id": conv_id,
                "init": {"model": response_text.split(":")[1] if ":" in response_text else "gemini-4-neon"},
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": conv_id,
                    "step_index": 0,
                    "state": "DONE",
                    "step_type": "user_input",
                },
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": conv_id,
                    "step_index": 1,
                    "state": "ACTIVE",
                    "step_type": "view_file",
                },
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": conv_id,
                    "step_index": 1,
                    "state": "DONE",
                    "step_type": "view_file",
                    "duration_seconds": 0.12,
                },
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": conv_id,
                    "step_index": 2,
                    "state": "ACTIVE",
                    "step_type": "agent_response",
                    "text_delta": response_text[:2],
                },
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": conv_id,
                    "step_index": 2,
                    "state": "ACTIVE",
                    "step_type": "agent_response",
                    "text_delta": response_text[2:],
                },
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": conv_id,
                    "step_index": 2,
                    "state": "DONE",
                    "step_type": "agent_response",
                    "duration_seconds": 0.25,
                    "usage": {"input_tokens": 120, "output_tokens": 45},
                },
            },
            {
                "event": "result",
                "result": {
                    "conversation_id": conv_id,
                    "status": "SUCCESS",
                    "response": response_text,
                    "num_turns": 1,
                    "usage": {"input_tokens": 120, "output_tokens": 45},
                },
            },
        ]
        per_line_delay = delay / max(len(ndjson_events), 1)
        self.stdout = _FakeStreamReader(
            [(json.dumps(evt) + "\n").encode("utf-8") for evt in ndjson_events],
            delay=per_line_delay,
        )
        self.stderr = _FakeStreamReader([], delay=0.0)

    async def communicate(self, input: bytes | None = None) -> tuple[bytes, bytes]:
        self.used_communicate = True
        self.received_input = input or b""
        await asyncio.sleep(self._delay)
        payload = json.dumps(
            {
                "response": self._response_text,
                "conversation_id": self._conv_id,
                "usage": {"input_tokens": 120, "output_tokens": 45},
            }
        )
        return payload.encode("utf-8"), b""

    def kill(self) -> None:
        self.returncode = -9

    async def wait(self) -> int:
        return self.returncode


async def test_concurrent_cli_dispatch_and_audit_jsonl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _setup_temp_squad_repo(tmp_path)
    monkeypatch.delenv("SQUAD_SUBAGENT_ACTIVE", raising=False)
    monkeypatch.delenv("SQUAD_ROUTER_DEPTH", raising=False)

    captured_calls: list[dict[str, Any]] = []
    ctx_backend = _FakeContext()
    ctx_qa = _FakeContext()

    async def _fake_exec(*cmd: str, **kwargs: Any) -> _FakeProcess:
        model = cmd[cmd.index("--model") + 1]
        effort = cmd[cmd.index("--effort") + 1]
        proc = _FakeProcess(
            delay=0.25,
            response_text=f"done:{model}:{effort}",
            conv_id=f"conv-{model}",
        )
        captured_calls.append(
            {
                "cmd": list(cmd),
                "env": kwargs.get("env", {}),
                "stdin": kwargs.get("stdin"),
                "proc": proc,
            }
        )
        return proc

    with (
        patch("squad_model_router.backends.shutil.which", return_value="/usr/local/bin/agy"),
        patch("squad_model_router.backends.asyncio.create_subprocess_exec", side_effect=_fake_exec),
    ):
        t0 = time.monotonic()
        res_backend, res_qa = await asyncio.gather(
            run_squad_agent(
                member="backend",
                task="Build endpoint",
                workspace_dir=str(repo),
                ctx=ctx_backend,  # type: ignore[arg-type]
            ),
            run_squad_agent(
                member="qa",
                task="Write tests",
                workspace_dir=str(repo),
                ctx=ctx_qa,  # type: ignore[arg-type]
            ),
        )
        elapsed = time.monotonic() - t0

    # Two 0.25s sleeps should finish concurrently well below 0.50s.
    assert elapsed < 0.45
    assert "model=gemini-4-neon" in res_backend
    assert "thinking=HIGH" in res_backend
    assert "done:gemini-4-neon:high" in res_backend

    assert "model=gemini-helium" in res_qa
    assert "thinking=MEDIUM" in res_qa
    assert "done:gemini-helium:medium" in res_qa

    assert len(captured_calls) == 2
    calls_by_model: dict[str, dict[str, Any]] = {}
    for call in captured_calls:
        cmd = call["cmd"]
        assert "--output-format" in cmd and "stream-json" in cmd
        assert "--dangerously-skip-permissions" in cmd
        assert call["stdin"] == asyncio.subprocess.DEVNULL
        assert call["env"]["SQUAD_SUBAGENT_ACTIVE"] == "1"
        assert call["env"]["SQUAD_ROUTER_DEPTH"] == "1"
        print_args = [arg for arg in cmd if arg.startswith("--print=")]
        assert len(print_args) == 1
        print_val = print_args[0][len("--print=") :]
        assert "provided on stdin" not in print_val
        assert "Use Clock.systemUTC()" in print_val
        calls_by_model[cmd[cmd.index("--model") + 1]] = {"prompt": print_val}

    assert "# Backend Charter" in calls_by_model["gemini-4-neon"]["prompt"]
    assert "Build endpoint" in calls_by_model["gemini-4-neon"]["prompt"]
    assert "# QA Charter" in calls_by_model["gemini-helium"]["prompt"]
    assert "Write tests" in calls_by_model["gemini-helium"]["prompt"]

    audit_path = repo / ".squad" / "logs" / "routing-audit.jsonl"
    lines = audit_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    records = [json.loads(line) for line in lines]

    started = {r["member"]: r for r in records if r["event"] == "started"}
    completed = {r["member"]: r for r in records if r["event"] == "completed"}
    assert set(started.keys()) == {"backend", "qa"}
    assert set(completed.keys()) == {"backend", "qa"}

    for member, model, thinking in (
        ("backend", "gemini-4-neon", "HIGH"),
        ("qa", "gemini-helium", "MEDIUM"),
    ):
        assert started[member]["status"] == "running"
        assert started[member]["model"] == model
        assert started[member]["thinking"] == thinking
        assert started[member]["cli_output_format"] == "stream-json"
        assert completed[member]["status"] == "ok"
        assert completed[member]["model"] == model
        assert completed[member]["thinking"] == thinking
        assert completed[member]["cli_output_format"] == "stream-json"
        assert completed[member]["stream_log"] == started[member]["stream_log"]
        stream_log = repo / completed[member]["stream_log"]
        assert stream_log.is_file()
        stream_events = [
            json.loads(line) for line in stream_log.read_text(encoding="utf-8").splitlines()
        ]
        assert stream_events[0]["event"] == "init"
        assert stream_events[-1]["event"] == "result"
        assert started[member]["run_id"] == completed[member]["run_id"]
        idx_start = next(
            i for i, r in enumerate(records)
            if r["event"] == "started" and r["member"] == member
        )
        idx_done = next(
            i for i, r in enumerate(records)
            if r["event"] == "completed" and r["member"] == member
        )
        assert idx_start < idx_done

    # Verify MCP context logs, deduplicated live step events, progress, and stderr output.
    assert any("Starting backend" in m and "gemini-4-neon" in m and "HIGH" in m for m in ctx_backend.infos)
    assert any("[view_file] ACTIVE" in m for m in ctx_backend.infos)
    assert any("[view_file] DONE" in m for m in ctx_backend.infos)
    agent_active_logs = [m for m in ctx_backend.infos if "[agent_response] ACTIVE" in m]
    assert len(agent_active_logs) == 1
    assert any("result status=SUCCESS turns=1" in m for m in ctx_backend.infos)
    assert any("Finished backend" in m and "gemini-4-neon" in m and "HIGH" in m for m in ctx_backend.infos)
    assert ctx_backend.progress_calls == [(0, 1), (1, 1)]

    assert any("Starting qa" in m and "gemini-helium" in m and "MEDIUM" in m for m in ctx_qa.infos)
    assert any("Finished qa" in m and "gemini-helium" in m and "MEDIUM" in m for m in ctx_qa.infos)
    assert ctx_qa.progress_calls == [(0, 1), (1, 1)]

    captured = capsys.readouterr()
    assert "Starting backend" in captured.err
    assert "Finished backend" in captured.err
    assert "Starting qa" in captured.err
    assert "Finished qa" in captured.err


async def test_windows_large_prompt_uses_and_cleans_scratch_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _setup_temp_squad_repo(tmp_path)
    monkeypatch.delenv("SQUAD_SUBAGENT_ACTIVE", raising=False)
    monkeypatch.delenv("SQUAD_ROUTER_DEPTH", raising=False)
    monkeypatch.setattr("squad_model_router.backends.sys.platform", "win32")
    monkeypatch.setattr("squad_model_router.backends._WINDOWS_MAX_PROMPT_CHARS", 100)

    observed_scratch_path: Path | None = None
    observed_scratch_content = ""
    observed_print_arg = ""

    async def _fake_exec(*cmd: str, **kwargs: Any) -> _FakeProcess:
        nonlocal observed_scratch_path, observed_scratch_content, observed_print_arg
        print_args = [arg for arg in cmd if arg.startswith("--print=")]
        assert len(print_args) == 1
        observed_print_arg = print_args[0][len("--print=") :]
        assert ".squad/.scratch/prompt-backend-" in observed_print_arg
        scratch_dir = repo / ".squad" / ".scratch"
        matches = list(scratch_dir.glob("prompt-backend-*.md"))
        assert len(matches) == 1
        observed_scratch_path = matches[0]
        observed_scratch_content = observed_scratch_path.read_text(encoding="utf-8")
        return _FakeProcess(delay=0.01, response_text="ok", conv_id="conv-win")

    with (
        patch("squad_model_router.backends.shutil.which", return_value="agy.exe"),
        patch("squad_model_router.backends.asyncio.create_subprocess_exec", side_effect=_fake_exec),
    ):
        result = await run_squad_agent(
            member="backend",
            task="Implement GET /recipes endpoint",
            workspace_dir=str(repo),
            ctx=_FakeContext(),  # type: ignore[arg-type]
        )

    assert "ok" in result
    assert "# Backend Charter" in observed_scratch_content
    assert "Implement GET /recipes endpoint" in observed_scratch_content
    assert observed_scratch_path is not None
    assert not observed_scratch_path.exists()


async def test_unlisted_member_falls_back_to_default_and_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _setup_temp_squad_repo(tmp_path)
    monkeypatch.delenv("SQUAD_SUBAGENT_ACTIVE", raising=False)
    monkeypatch.delenv("SQUAD_ROUTER_DEPTH", raising=False)

    async def _fake_exec(*cmd: str, **kwargs: Any) -> _FakeProcess:
        return _FakeProcess(delay=0.01, response_text="fallback-ok", conv_id="conv-ash")

    with (
        patch("squad_model_router.backends.shutil.which", return_value="/usr/local/bin/agy"),
        patch("squad_model_router.backends.asyncio.create_subprocess_exec", side_effect=_fake_exec),
    ):
        result = await run_squad_agent(
            member="ash",
            task="Summarize domain trade-offs",
            workspace_dir=str(repo),
            ctx=_FakeContext(),  # type: ignore[arg-type]
        )

    assert "model=gemini-4-hydrogen" in result
    assert "thinking=MEDIUM" in result
    assert "fallback=default" in result
    assert "fallback-ok" in result

    audit_path = repo / ".squad" / "logs" / "routing-audit.jsonl"
    records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
    completed = next(r for r in records if r["event"] == "completed")
    assert completed["member"] == "ash"
    assert completed["used_fallback"] is True


@pytest.mark.parametrize("backend", ["orphan", "two-layer", "sqlite"])
def test_assemble_prompt_non_local_state_backend(
    tmp_path: Path,
    backend: str,
) -> None:
    repo = _setup_temp_squad_repo(tmp_path)
    (repo / ".squad" / "config.json").write_text(
        json.dumps({"version": 1, "stateBackend": backend}),
        encoding="utf-8",
    )
    (repo / ".squad" / "decisions.md").unlink()

    route = resolve_route(load_routing_config(repo), "backend")
    prompt = assemble_prompt(
        repo_root=repo,
        workspace_dir=repo,
        route=route,
        task="Add endpoint",
    )

    assert "_No recorded team decisions found._" not in prompt
    assert f"**State Backend:** `{backend}`" in prompt
    assert 'squad_state_read("decisions.md")' in prompt
    assert f"`{backend}` state backend" in prompt


def test_assemble_prompt_linked_team_root(tmp_path: Path) -> None:
    shared_team = tmp_path / "shared-team"
    (shared_team / ".squad" / "agents" / "ripley").mkdir(parents=True)
    (shared_team / ".squad" / "agents" / "ripley" / "charter.md").write_text(
        "# Ripley Charter\nShared team software architect.\n",
        encoding="utf-8",
    )
    (shared_team / ".squad" / "decisions.md").write_text(
        "# Shared Decisions\n\n### Prefer immutable records\n",
        encoding="utf-8",
    )

    project = tmp_path / "project"
    (project / ".squad").mkdir(parents=True)
    (project / ".squad" / "config.json").write_text(
        json.dumps({"version": 1, "teamRoot": "../shared-team"}),
        encoding="utf-8",
    )
    cfg = json.loads(DEFAULT_ROUTING.read_text(encoding="utf-8"))
    cfg["members"]["ripley"] = {"model": "gemini-4-carbon", "thinking": "HIGH"}
    (project / ".squad" / "routing.json").write_text(
        json.dumps(cfg, indent=2) + "\n",
        encoding="utf-8",
    )

    route = resolve_route(load_routing_config(project), "ripley")
    prompt = assemble_prompt(
        repo_root=project,
        workspace_dir=project,
        route=route,
        task="Review module boundaries",
    )

    assert "# Ripley Charter" in prompt
    assert "Shared team software architect." in prompt
    assert "Prefer immutable records" in prompt
    assert "LINKED TEAM SQUAD DIR" in prompt
    assert str((shared_team / ".squad").resolve()) in prompt


async def test_cli_json_output_format_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _setup_temp_squad_repo(tmp_path)
    routing_path = repo / ".squad" / "routing.json"
    cfg = json.loads(routing_path.read_text(encoding="utf-8"))
    cfg["cli_output_format"] = "json"
    routing_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    monkeypatch.delenv("SQUAD_SUBAGENT_ACTIVE", raising=False)
    monkeypatch.delenv("SQUAD_ROUTER_DEPTH", raising=False)
    monkeypatch.delenv("SQUAD_CLI_OUTPUT_FORMAT", raising=False)

    created_procs: list[_FakeProcess] = []
    seen_cmds: list[list[str]] = []

    async def _fake_exec(*cmd: str, **kwargs: Any) -> _FakeProcess:
        seen_cmds.append(list(cmd))
        proc = _FakeProcess(
            delay=0.01,
            response_text="json-mode-ok",
            conv_id="conv-json",
            output_format="json",
        )
        created_procs.append(proc)
        return proc

    with (
        patch("squad_model_router.backends.shutil.which", return_value="/usr/local/bin/agy"),
        patch("squad_model_router.backends.asyncio.create_subprocess_exec", side_effect=_fake_exec),
    ):
        result = await run_squad_agent(
            member="backend",
            task="Run in quiet json mode",
            workspace_dir=str(repo),
            ctx=_FakeContext(),  # type: ignore[arg-type]
        )

    assert "json-mode-ok" in result
    assert len(seen_cmds) == 1
    cmd = seen_cmds[0]
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert created_procs[0].used_communicate is True
    assert not (repo / ".squad" / "logs" / "runs").exists()

    audit_path = repo / ".squad" / "logs" / "routing-audit.jsonl"
    records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
    assert all(r["cli_output_format"] == "json" and r["stream_log"] is None for r in records)
