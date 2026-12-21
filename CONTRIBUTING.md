# Contributing & Agent Guide

Guidelines for maintaining **Copilot Squad Antigravity Model Router** (`squad-model-router`).

## Repository Layout

- `plugin.json` — Strict Antigravity Native Plugin manifest (do not add unknown top-level fields).
- `mcp_config.json` — Bundled stdio MCP server (`"router"`) launched via `uvx --from ${PLUGIN_ROOT}/router squad-model-router`.
- `hooks.json` — `PostToolUse` hook that keeps `.agents/agents/squad.md` patched and syncs `.squad/routing.json` from `.squad/team.md` after `squad init`, `squad cast`, `squad client sync`, or `squad upgrade`.
- `rules/AGENTS.md` — Always-on rule injected when the plugin is enabled in a Squad workspace.
- `skills/squad-routing-setup/SKILL.md` — On-demand setup runbook skill.
- `scripts/` — Zero-dependency Node.js ESM helpers (`patch-squad-adapter.mjs`, `sync-routing-members.mjs`, `register-squad-mcp.mjs`, `configure-agy-settings.mjs`, `install-router-plugin.mjs`, `bootstrap-squad-repo.mjs`, `uninstall-squad-repo.mjs`, `bump-version.mjs`).
- `templates/` — Universal starter `.squad/routing.json` (`default` + 4 built-ins + ACP `permissions`), Antigravity dispatch adapter block, and charter `## Model` snippet.
- `router/` — `uvx`-installable Python MCP server (`squad_model_router`) + pytest suite:
  - `config.py` — Routing loader, unified `acp` backend validation, Carbon cap clamp, `stream_logs` / `acp_sandbox` flags, and permission policy resolution.
  - `policy.py` — Deterministic ACP `session/request_permission` policy engine.
  - `mcp_discovery.py` — Discovers non-router MCP servers and formats them for ACP `session/new`.
  - `backends.py` — Ephemeral `agy acp --stdio` JSON-RPC client backend.
  - `prompt.py` — Clean-context prompt assembler honoring `stateBackend` and `teamRoot`.
  - `audit.py` — Async-safe JSONL audit logger.
  - `server.py` — FastMCP stdio server exposing `run_squad_agent`, `wait_squad_agent`, and `cancel_squad_agent`.
- `examples/routing/routing.example.json` — Full custom-cast routing example.
- `examples/devcontainer/` — Sample Dev Container configurations (Option 1 default, Option 2 sandbox-enabled).

## Design Invariants (Do Not Break)

1. **`plugin.json` schema:** Only use documented Antigravity top-level fields (`name`, `displayName`, `version`, `description`, `logo`, `suggestedPrompts`, `author`, `homepage`, `repository`, `disabled`).
2. **`mcp_config.json` server key:** Keep `"router"` short so `mcp_<plugin>_<server>_<tool>` stays within Antigravity's 64-character limit.
3. **`hooks.json` matcher:** Always use `"matcher": "run_command"` (never `"Bash"`, which `agy plugin validate --strict` rejects). Hook `--from-hook` mode must print strict `{}` to `stdout` and exit `0`.
4. **`squad.md` frontmatter:** `patch-squad-adapter.mjs` must keep `inheritMcp: true`, `inheritCustomizations: true`, strip both `invoke_subagent` and `call_mcp_tool` from `tools: [...]`, and strip any legacy duplicate `squad_model_router` / `squad_sdk_router` entry from `mcpServers:` (preserving `squad_state`) so `agy --agent squad` inherits a single router MCP instance from `mcp_config.json` (avoiding `_JOBS` split-brain across duplicate processes).
5. **ACP transport (`router/src/squad_model_router/backends.py`):**
   - Launch ephemeral `agy acp --stdio --include-default-customizations=false` subprocesses (adding `--sandbox` only when `acp_sandbox` is enabled). Never pass `--dangerously-skip-permissions`.
   - Attach discovered non-router MCP servers inline via `session/new` `mcpServers`, excluding all `squad_*_router` variants.
   - Pin `model`, `thought_level`, and `mode="default"` via `session/set_config_option` before `session/prompt`.
   - Send a bounded (`2s`) `session/cancel` on timeout, idle timeout (`idle_timeout_seconds`, default `180s`), or cancellation, shield `finally:` cleanup (`_terminate_process` + `agy conversations clean --yes <session_id>`) via `anyio.CancelScope(shield=True)` when available, and clean up ephemeral `sessionId` conversations according to `cleanup_conversations` (`always` / `on_success` / `never`, default `always`), best-effort so cleanup failures never mask specialist results.
   - Keep long-running jobs alive across chunked `mcp_wait_slice_seconds` waits (default `120s`, below `agy`'s `180s` MCP ceiling) so coordinators can continue via `wait_squad_agent(run_id)` or stop early via `cancel_squad_agent(run_id)`.
6. **Fail-closed permission policy (`router/src/squad_model_router/policy.py`):**
   - Evaluate every `session/request_permission` callback deterministically.
   - Always deny nested recursion (`run_squad_agent`, `wait_squad_agent`, `cancel_squad_agent`, `invoke_subagent`, any `squad_*_router` MCP server) even under `mode="allow_all"`.
   - Unknown tools fail closed (denied).
7. **Recursion guard:** Always inject `SQUAD_SUBAGENT_ACTIVE=1` and increment `SQUAD_ROUTER_DEPTH` in child worker processes, and keep all router name variants excluded in `mcp_discovery.py`.
8. **Dev Container `uv` feature:** Always use `ghcr.io/mvisosky/devcontainer-features/uv:0` in examples (never `ghcr.io/va-h/devcontainers-features/uv:1`).
9. **Never touch `.squad/casting/*`:** Those files are checksummed by Copilot Squad.

## Verification Commands

Run after any change:

```bash
# Python unit tests
uv run --directory router --extra dev pytest -v

# Node script syntax checks
node --check scripts/patch-squad-adapter.mjs
node --check scripts/sync-routing-members.mjs
node --check scripts/register-squad-mcp.mjs
node --check scripts/configure-agy-settings.mjs
node --check scripts/install-router-plugin.mjs
node --check scripts/bootstrap-squad-repo.mjs
node --check scripts/uninstall-squad-repo.mjs
node --check scripts/bump-version.mjs

# Strict Antigravity plugin validation
agy plugin validate --strict .
```
