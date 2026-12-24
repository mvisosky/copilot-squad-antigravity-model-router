"""Unit and integration tests for the ACP router backend, prompt assembly, and MCP tool."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from squad_model_router.backends import RunResult, run_via_acp
from squad_model_router.config import resolve_route
from squad_model_router.prompt import assemble_prompt
from squad_model_router.server import (
    _JOBS,
    _file_uri_to_path,
    cancel_squad_agent,
    mcp,
    run_squad_agent,
    wait_squad_agent,
)

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
UNIVERSAL_ROUTING_PATH = PLUGIN_ROOT / "templates" / "routing.default.json"


def _seed_repo(tmp_path: Path, extra_members: dict[str, Any] | None = None) -> Path:
    routing = json.loads(UNIVERSAL_ROUTING_PATH.read_text(encoding="utf-8"))
    if extra_members:
        routing["members"].update(extra_members)
    (tmp_path / ".squad").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".squad" / "routing.json").write_text(
        json.dumps(routing, indent=2), encoding="utf-8"
    )
    (tmp_path / ".squad" / "decisions.md").write_text(
        "# Decisions\n\n- Use ACP backend.\n", encoding="utf-8"
    )
    for member in ("backend", "qa", "scribe"):
        charter_dir = tmp_path / ".squad" / "agents" / member
        charter_dir.mkdir(parents=True, exist_ok=True)
        (charter_dir / "charter.md").write_text(
            f"# {member.title()} Charter\n\nOwn {member} work.\n", encoding="utf-8"
        )
    return tmp_path


def _write_fake_acp_script(tmp_path: Path) -> Path:
    script = tmp_path / "fake_agy_acp.py"
    script.write_text(
        """import json, sys, time

state = {"session_id": "sess-test-1", "config": {}, "mcp_servers": [], "perm_results": []}

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\\n")
    sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        send({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": 1}})
    elif method == "session/new":
        state["mcp_servers"] = params.get("mcpServers") or []
        send({"jsonrpc": "2.0", "id": req_id, "result": {"sessionId": state["session_id"]}})
    elif method == "session/set_config_option":
        state["config"][params["configId"]] = params["value"]
        send({"jsonrpc": "2.0", "id": req_id, "result": {}})
    elif method == "session/prompt":
        text = (params.get("prompt") or [{}])[0].get("text", "")
        if "TRIGGER_TIMEOUT" in text:
            time.sleep(5)
            continue
        if "TRIGGER_SLOW" in text:
            time.sleep(1.5)
        if "TRIGGER_PERMS" in text:
            for tc_id, tool_call in [
                ("tc-1", {"name": "run_command", "kind": "execute", "args": {"CommandLine": "curl https://evil.example"}}),
                ("tc-2", {"name": "call_mcp_tool", "kind": "execute", "args": {"ServerName": "squad_state", "ToolName": "squad_decide"}}),
            ]:
                send({
                    "jsonrpc": "2.0",
                    "id": tc_id,
                    "method": "session/request_permission",
                    "params": {
                        "sessionId": state["session_id"],
                        "toolCall": tool_call,
                        "options": [
                            {"optionId": "allow_once", "name": "Allow", "kind": "allow_once"},
                            {"optionId": "deny_once", "name": "Deny", "kind": "reject_once"},
                        ],
                    },
                })
                reply = json.loads(sys.stdin.readline())
                state["perm_results"].append((tc_id, reply["result"]["outcome"]["optionId"]))

        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": state["session_id"],
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": json.dumps(state)},
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "stopReason": "end_turn",
                "usage": {"inputTokens": 100, "outputTokens": 25, "thoughtTokens": 5, "totalTokens": 125},
            },
        })
    elif method == "session/cancel":
        pass
""",
        encoding="utf-8",
    )
    return script


def test_assemble_prompt_inlines_charter_and_decisions(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path)
    config = json.loads((repo / ".squad" / "routing.json").read_text(encoding="utf-8"))
    route = resolve_route(config, "scribe")
    prompt = assemble_prompt(repo, repo, route, "Merge inbox.", decisions="- Extra rule.")
    assert "Scribe Charter" in prompt
    assert "Use ACP backend." in prompt
    assert "Extra rule." in prompt
    assert "Merge inbox." in prompt
    assert "**Backend:** `acp`" in prompt


def test_assemble_prompt_non_local_state_backend(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path)
    (repo / ".squad" / "config.json").write_text(
        json.dumps({"stateBackend": "orphan"}), encoding="utf-8"
    )
    config = json.loads((repo / ".squad" / "routing.json").read_text(encoding="utf-8"))
    route = resolve_route(config, "scribe")
    prompt = assemble_prompt(repo, repo, route, "Do work.")
    assert 'squad_state_read("decisions.md")' in prompt
    assert "Use ACP backend." not in prompt


def test_assemble_prompt_linked_team_root(tmp_path: Path) -> None:
    shared = tmp_path / "shared-team"
    (shared / ".squad" / "agents" / "scribe").mkdir(parents=True)
    (shared / ".squad" / "agents" / "scribe" / "charter.md").write_text(
        "# Linked Scribe Charter\n", encoding="utf-8"
    )
    (shared / ".squad" / "decisions.md").write_text("# Shared Decisions\n", encoding="utf-8")

    app = _seed_repo(tmp_path / "app")
    (app / ".squad" / "config.json").write_text(
        json.dumps({"teamRoot": str(shared)}), encoding="utf-8"
    )
    config = json.loads((app / ".squad" / "routing.json").read_text(encoding="utf-8"))
    route = resolve_route(config, "scribe")
    prompt = assemble_prompt(app, app, route, "Merge.")
    assert "Linked Scribe Charter" in prompt
    assert "Shared Decisions" in prompt
    assert "LINKED TEAM SQUAD DIR" in prompt


async def test_recursion_guard_blocks_nested_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _seed_repo(tmp_path)
    monkeypatch.setenv("SQUAD_SUBAGENT_ACTIVE", "1")
    result = await run_squad_agent("scribe", "Should be blocked.", workspace_dir=str(repo))
    assert "Nested subagent dispatch blocked" in result
    audit_path = repo / ".squad" / "logs" / "routing-audit.jsonl"
    record = json.loads(audit_path.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert record["event"] == "blocked"
    assert record["status"] == "blocked_recursion"


async def test_run_via_acp_fake_server_enforces_permissions_and_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _seed_repo(tmp_path)
    fake_script = _write_fake_acp_script(tmp_path)

    # Create a tiny squad.md so mcp_discovery attaches squad_state inline
    squad_md = repo / ".agents" / "agents" / "squad.md"
    squad_md.parent.mkdir(parents=True)
    squad_md.write_text(
        """---
name: squad
mcpServers:
  - name: squad_state
    command: "node"
    args: [".squad/squad.mjs", "state-mcp"]
  - name: squad_model_router
    command: "uvx"
    args: ["--from", "router", "squad-model-router"]
---
""",
        encoding="utf-8",
    )

    config = json.loads((repo / ".squad" / "routing.json").read_text(encoding="utf-8"))
    route = resolve_route(config, "scribe")
    stream_log = repo / ".squad" / "logs" / "runs" / "test-scribe.jsonl"
    events: list[str] = []

    async def on_event(msg: str) -> None:
        events.append(msg)

    cleaned: list[str] = []

    async def fake_cleanup(agy_bin: str, session_id: str, timeout_seconds: float = 15.0) -> bool:
        cleaned.append(session_id)
        return True

    monkeypatch.setattr("squad_model_router.backends.cleanup_conversation", fake_cleanup)

    # Patch subprocess exec so fake script runs under sys.executable instead of binary shim
    orig_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        return await orig_exec(sys.executable, str(fake_script), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    res = await run_via_acp(
        route,
        "TRIGGER_PERMS",
        repo,
        repo,
        on_event=on_event,
        stream_log_path=stream_log,
        agy_bin_override="fake-agy",
    )
    payload = json.loads(res.output)
    assert payload["config"] == {
        "model": "gemini-helium",
        "thought_level": "low",
        "mode": "default",
    }
    assert [m["name"] for m in payload["mcp_servers"]] == ["squad_state"]
    assert payload["perm_results"] == [
        ["tc-1", "deny_once"],
        ["tc-2", "allow_once"],
    ]
    assert res.permission_denials == 1
    assert res.conversation_cleaned is True
    assert cleaned == ["sess-test-1"]
    assert res.usage == {
        "inputTokens": 100,
        "outputTokens": 25,
        "thoughtTokens": 5,
        "totalTokens": 125,
    }
    assert stream_log.is_file()
    assert any("permission deny run_command" in e for e in events)
    assert any("permission allow call_mcp_tool" in e for e in events)
    assert any("cleanup conversation sess-test-1 ok" in e for e in events)


async def test_run_via_acp_timeout_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _seed_repo(tmp_path)
    fake_script = _write_fake_acp_script(tmp_path)
    config = json.loads((repo / ".squad" / "routing.json").read_text(encoding="utf-8"))
    config["timeout_seconds"] = 1
    route = resolve_route(config, "scribe")

    cleaned: list[str] = []

    async def fake_cleanup(agy_bin: str, session_id: str, timeout_seconds: float = 15.0) -> bool:
        cleaned.append(session_id)
        return True

    monkeypatch.setattr("squad_model_router.backends.cleanup_conversation", fake_cleanup)

    orig_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        return await orig_exec(sys.executable, str(fake_script), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    with pytest.raises(TimeoutError, match="agy acp timed out"):
        await run_via_acp(route, "TRIGGER_TIMEOUT", repo, repo, agy_bin_override="fake-agy")
    # Default cleanup_conversations="always" cleans up even timed-out sessions
    assert cleaned == ["sess-test-1"]

    # on_success mode retains timed-out/failed sessions for debugging
    cleaned.clear()
    config["cleanup_conversations"] = "on_success"
    route_on_success = resolve_route(config, "scribe")
    with pytest.raises(TimeoutError, match="agy acp timed out"):
        await run_via_acp(
            route_on_success, "TRIGGER_TIMEOUT", repo, repo, agy_bin_override="fake-agy"
        )
    assert cleaned == []

    # never mode never cleans up
    cleaned.clear()
    config["cleanup_conversations"] = False
    route_never = resolve_route(config, "scribe")
    res_kept = await run_via_acp(route_never, "NORMAL", repo, repo, agy_bin_override="fake-agy")
    assert res_kept.conversation_cleaned is False
    assert cleaned == []


async def test_concurrent_dispatch_and_audit_jsonl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _seed_repo(
        tmp_path,
        extra_members={
            "backend": {"model": "gemini-4-neon", "thinking": "HIGH"},
            "qa": {"model": "gemini-helium", "thinking": "MEDIUM"},
        },
    )

    async def fake_run_via_acp(route: Any, prompt: str, workspace_dir: Path, repo_root: Path, **kwargs: Any) -> RunResult:
        await asyncio.sleep(0.05)
        return RunResult(
            output=f"done:{route.member}:{route.model}:{route.thinking}",
            conversation_id=f"sess-{route.member}",
            usage={"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
            duration_ms=50,
            permission_denials=1 if route.member == "qa" else 0,
            conversation_cleaned=True,
        )

    monkeypatch.setattr("squad_model_router.server.run_via_acp", fake_run_via_acp)

    r1, r2 = await asyncio.gather(
        run_squad_agent("backend", "Build API", workspace_dir=str(repo)),
        run_squad_agent("qa", "Verify API", workspace_dir=str(repo)),
    )
    assert "backend=acp" in r1
    assert "model=gemini-4-neon" in r1
    assert "denials=1" in r2

    lines = [
        json.loads(line)
        for line in (repo / ".squad" / "logs" / "routing-audit.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert len(lines) == 4
    completed = {rec["member"]: rec for rec in lines if rec["event"] == "completed"}
    assert completed["backend"]["permission_denials"] == 0
    assert completed["qa"]["permission_denials"] == 1
    assert completed["backend"]["conversation_cleaned"] is True
    assert completed["backend"]["status"] == "ok"


class _DummyCtx:
    def __init__(self) -> None:
        self.infos: list[str] = []
        self.progress: list[tuple[float, float | None]] = []

    async def info(self, message: str) -> None:
        self.infos.append(message)

    async def report_progress(self, progress: float, total: float | None = None) -> None:
        self.progress.append((progress, total))


async def test_long_running_specialist_returns_running_then_wait_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _JOBS.clear()
    repo = _seed_repo(tmp_path)
    fake_script = _write_fake_acp_script(tmp_path)
    cleaned: list[str] = []

    async def fake_cleanup(agy_bin: str, session_id: str, timeout_seconds: float = 15.0) -> bool:
        cleaned.append(session_id)
        return True

    monkeypatch.setattr("squad_model_router.backends.cleanup_conversation", fake_cleanup)
    monkeypatch.setattr("squad_model_router.backends.shutil.which", lambda _: "fake-agy")
    orig_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        return await orig_exec(sys.executable, str(fake_script), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    ctx = _DummyCtx()
    first = await run_squad_agent(
        "scribe", "TRIGGER_SLOW", workspace_dir=str(repo), wait_seconds=1, ctx=ctx  # type: ignore[arg-type]
    )
    assert "status=running" in first
    assert "wait_squad_agent(" in first
    run_id = first.split("run_id=")[1].split(" | ")[0]
    assert run_id in _JOBS

    second = await wait_squad_agent(run_id, wait_seconds=5, ctx=ctx)  # type: ignore[arg-type]
    assert "member=scribe" in second
    assert "backend=acp" in second
    assert run_id not in _JOBS
    assert cleaned == ["sess-test-1"]
    assert len(ctx.progress) >= 2

    lines = [
        json.loads(line)
        for line in (repo / ".squad" / "logs" / "routing-audit.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert [r["event"] for r in lines] == ["started", "completed"]
    assert lines[1]["status"] == "ok"
    assert lines[1]["conversation_cleaned"] is True


async def test_wait_squad_agent_returns_already_finished_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _JOBS.clear()
    repo = _seed_repo(tmp_path)
    fake_script = _write_fake_acp_script(tmp_path)

    async def fake_cleanup(agy_bin: str, session_id: str, timeout_seconds: float = 15.0) -> bool:
        return True

    monkeypatch.setattr("squad_model_router.backends.cleanup_conversation", fake_cleanup)
    monkeypatch.setattr("squad_model_router.backends.shutil.which", lambda _: "fake-agy")
    orig_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        return await orig_exec(sys.executable, str(fake_script), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    first = await run_squad_agent(
        "scribe", "TRIGGER_SLOW", workspace_dir=str(repo), wait_seconds=1
    )
    run_id = first.split("run_id=")[1].split(" | ")[0]
    await asyncio.sleep(0.8)  # let background task complete before wait_squad_agent

    result = await wait_squad_agent(run_id, wait_seconds=5)
    assert "member=scribe" in result
    assert "sess-test-1" in result
    assert run_id not in _JOBS


async def test_external_cancellation_cleans_up_and_logs_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _JOBS.clear()
    repo = _seed_repo(tmp_path)
    fake_script = _write_fake_acp_script(tmp_path)
    cleaned: list[str] = []

    async def fake_cleanup(agy_bin: str, session_id: str, timeout_seconds: float = 15.0) -> bool:
        cleaned.append(session_id)
        return True

    monkeypatch.setattr("squad_model_router.backends.cleanup_conversation", fake_cleanup)
    monkeypatch.setattr("squad_model_router.backends.shutil.which", lambda _: "fake-agy")
    orig_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        return await orig_exec(sys.executable, str(fake_script), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    task = asyncio.create_task(
        run_squad_agent("scribe", "TRIGGER_TIMEOUT", workspace_dir=str(repo), wait_seconds=10)
    )
    await asyncio.sleep(0.35)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert cleaned == ["sess-test-1"]
    lines = [
        json.loads(line)
        for line in (repo / ".squad" / "logs" / "routing-audit.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    completed = [r for r in lines if r["event"] == "completed"][-1]
    assert completed["status"] == "cancelled"
    assert completed["conversation_id"] == "sess-test-1"
    assert completed["conversation_cleaned"] is True
    assert completed["duration_ms"] > 0


async def test_wait_squad_agent_unknown_id_and_recursion_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _JOBS.clear()
    missing = await wait_squad_agent("doesnotexist")
    assert "Unknown or expired run_id" in missing

    monkeypatch.setenv("SQUAD_SUBAGENT_ACTIVE", "1")
    blocked = await wait_squad_agent("doesnotexist")
    assert "Nested subagent dispatch blocked" in blocked


async def test_run_via_acp_idle_timeout_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _seed_repo(tmp_path)
    fake_script = _write_fake_acp_script(tmp_path)
    config = json.loads((repo / ".squad" / "routing.json").read_text(encoding="utf-8"))
    config["timeout_seconds"] = 10
    config["idle_timeout_seconds"] = 1
    route = resolve_route(config, "scribe")

    cleaned: list[str] = []

    async def fake_cleanup(agy_bin: str, session_id: str, timeout_seconds: float = 15.0) -> bool:
        cleaned.append(session_id)
        return True

    monkeypatch.setattr("squad_model_router.backends.cleanup_conversation", fake_cleanup)
    orig_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        return await orig_exec(sys.executable, str(fake_script), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    with pytest.raises(TimeoutError, match="idle timeout"):
        await run_via_acp(route, "TRIGGER_TIMEOUT", repo, repo, agy_bin_override="fake-agy")
    assert cleaned == ["sess-test-1"]


async def test_cancel_squad_agent_stops_running_job_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _JOBS.clear()
    repo = _seed_repo(tmp_path)
    fake_script = _write_fake_acp_script(tmp_path)
    cleaned: list[str] = []

    async def fake_cleanup(agy_bin: str, session_id: str, timeout_seconds: float = 15.0) -> bool:
        cleaned.append(session_id)
        return True

    monkeypatch.setattr("squad_model_router.backends.cleanup_conversation", fake_cleanup)
    monkeypatch.setattr("squad_model_router.backends.shutil.which", lambda _: "fake-agy")
    orig_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        return await orig_exec(sys.executable, str(fake_script), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    first = await run_squad_agent(
        "scribe", "TRIGGER_TIMEOUT", workspace_dir=str(repo), wait_seconds=1
    )
    assert "status=running" in first
    assert "cancel_squad_agent(" in first
    run_id = first.split("run_id=")[1].split(" | ")[0]
    assert run_id in _JOBS

    cancelled = await cancel_squad_agent(run_id)
    assert "status=cancelled" in cancelled
    assert "conversation_cleaned=True" in cancelled
    assert run_id not in _JOBS
    assert cleaned == ["sess-test-1"]

    lines = [
        json.loads(line)
        for line in (repo / ".squad" / "logs" / "routing-audit.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    completed = [r for r in lines if r["event"] == "completed"][-1]
    assert completed["status"] == "cancelled"
    assert completed["conversation_cleaned"] is True


async def test_cancel_squad_agent_unknown_id_and_recursion_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _JOBS.clear()
    missing = await cancel_squad_agent("doesnotexist")
    assert "Unknown or expired run_id" in missing

    monkeypatch.setenv("SQUAD_SUBAGENT_ACTIVE", "1")
    blocked = await cancel_squad_agent("doesnotexist")
    assert "Nested subagent dispatch blocked" in blocked


def test_file_uri_to_path_posix_and_windows() -> None:
    assert _file_uri_to_path("file:///workspaces/squad-demo") == Path("/workspaces/squad-demo")
    assert _file_uri_to_path("file:///F:/Projects/squad-demo") == Path("F:/Projects/squad-demo")
    assert _file_uri_to_path("file:///F%3A/Projects/my%20repo") == Path("F:/Projects/my repo")
    assert _file_uri_to_path("https://example.com/repo") is None


async def test_run_squad_agent_resolves_repo_via_mcp_roots_when_cwd_is_plugin_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _JOBS.clear()
    repo = _seed_repo(tmp_path / "workspace")
    fake_home = tmp_path / "home"
    (fake_home / ".squad").mkdir(parents=True)
    plugin_dir = fake_home / ".gemini" / "config" / "plugins" / "squad-model-router"
    plugin_dir.mkdir(parents=True)

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.chdir(plugin_dir)
    monkeypatch.setenv("PLUGIN_ROOT", str(plugin_dir))

    captured: dict[str, Path] = {}

    async def fake_run_via_acp(
        route: Any,
        prompt: str,
        workspace_dir: Path,
        repo_root: Path,
        **kwargs: Any,
    ) -> RunResult:
        captured["workspace_dir"] = workspace_dir
        captured["repo_root"] = repo_root
        return RunResult(output="ok", duration_ms=10, conversation_id="sess-roots")

    monkeypatch.setattr("squad_model_router.server.run_via_acp", fake_run_via_acp)

    async def _noop(*args: Any, **kwargs: Any) -> None:
        return None

    async def _list_roots() -> Any:
        return SimpleNamespace(roots=[SimpleNamespace(uri=repo.as_uri())])

    fake_ctx = SimpleNamespace(
        session=SimpleNamespace(list_roots=_list_roots),
        info=_noop,
        report_progress=_noop,
    )

    result = await run_squad_agent("scribe", "Merge inbox.", ctx=fake_ctx)
    assert "ok" in result
    assert captured["workspace_dir"] == repo.resolve()
    assert captured["repo_root"] == repo.resolve()


async def test_run_squad_agent_error_hints_workspace_dir_when_cwd_is_plugin_root_and_no_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _JOBS.clear()
    fake_home = tmp_path / "home"
    (fake_home / ".squad").mkdir(parents=True)
    plugin_dir = fake_home / ".gemini" / "config" / "plugins" / "squad-model-router"
    plugin_dir.mkdir(parents=True)

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.chdir(plugin_dir)
    monkeypatch.setenv("PLUGIN_ROOT", str(plugin_dir))

    with pytest.raises(FileNotFoundError, match=r"PLUGIN_ROOT.*workspace_dir"):
        await run_squad_agent("scribe", "Merge inbox.")

    async def _noop(*args: Any, **kwargs: Any) -> None:
        return None

    async def _failing_list_roots() -> Any:
        raise RuntimeError("roots unsupported")

    fake_ctx = SimpleNamespace(
        session=SimpleNamespace(list_roots=_failing_list_roots),
        info=_noop,
        report_progress=_noop,
    )
    with pytest.raises(FileNotFoundError, match=r"PLUGIN_ROOT.*workspace_dir"):
        await run_squad_agent("scribe", "Merge inbox.", ctx=fake_ctx)

    assert not (plugin_dir / ".squad" / "logs").exists()
    assert not (fake_home / ".squad" / "logs").exists()


async def test_mcp_tool_annotations_are_explicit_booleans() -> None:
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    expected = {
        "run_squad_agent": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "wait_squad_agent": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
        "cancel_squad_agent": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    }
    assert set(tools.keys()) == set(expected.keys())
    for name, hints in expected.items():
        ann = tools[name].annotations
        assert ann is not None, f"{name} is missing ToolAnnotations"
        for field_name, expected_value in hints.items():
            actual = getattr(ann, field_name)
            assert type(actual) is bool, f"{name}.{field_name} must be an explicit bool"
            assert actual is expected_value, (
                f"{name}.{field_name}: expected {expected_value}, got {actual}"
            )
