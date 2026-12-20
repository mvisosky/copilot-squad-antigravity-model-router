# Contributing & Agent Guide

Guidelines for maintaining **Copilot Squad Antigravity Model Router** (`squad-model-router`).

## Repository Layout

- `plugin.json` — Strict Antigravity Native Plugin manifest (do not add unknown top-level fields).
- `mcp_config.json` — Bundled stdio MCP server (`"router"`) launched via `uvx --from ${PLUGIN_ROOT}/router squad-model-router`.
- `hooks.json` — `PostToolUse` hook that keeps `.agents/agents/squad.md` patched and syncs `.squad/routing.json` from `.squad/team.md` after `squad init`, `squad cast`, `squad client sync`, or `squad upgrade`.
- `rules/AGENTS.md` — Always-on rule injected when the plugin is enabled in a Squad workspace.
- `skills/squad-routing-setup/SKILL.md` — On-demand setup runbook skill.
- `scripts/` — Zero-dependency Node.js ESM helpers (`patch-squad-adapter.mjs`, `sync-routing-members.mjs`, `register-squad-mcp.mjs`, `configure-agy-settings.mjs`, `install-router-plugin.mjs`, `bootstrap-squad-repo.mjs`, `uninstall-squad-repo.mjs`).
- `templates/` — Universal starter `.squad/routing.json` (`default` + 4 built-ins), Antigravity dispatch adapter block, and charter `## Model` snippet.
- `router/` — `uvx`-installable Python MCP server (`squad_model_router`) + pytest suite.
- `examples/routing/routing.example.json` — Full custom-cast routing example.
- `examples/devcontainer/` — Sample Dev Container configurations (Option 1 default, Option 2 sandbox-enabled).

## Design Invariants (Do Not Break)

1. **`plugin.json` schema:** Only use documented Antigravity top-level fields (`name`, `displayName`, `version`, `description`, `logo`, `suggestedPrompts`, `author`, `homepage`, `repository`, `disabled`).
2. **`mcp_config.json` server key:** Keep `"router"` short so `mcp_<plugin>_<server>_<tool>` stays within Antigravity's 64-character limit.
3. **`hooks.json` matcher:** Always use `"matcher": "run_command"` (never `"Bash"`, which `agy plugin validate --strict` rejects). Hook `--from-hook` mode must print strict `{}` to `stdout` and exit `0`.
4. **`squad.md` frontmatter:** `patch-squad-adapter.mjs` must keep `inheritMcp: true`, `inheritCustomizations: true`, strip both `invoke_subagent` and `call_mcp_tool` from `tools: [...]`, and attach `squad_model_router` using a cross-platform portable `node -e` launcher (never hardcode host absolute paths).
5. **Headless CLI transport (`router/src/squad_model_router/backends.py`):**
   - Pass the assembled prompt via `f"--print={cli_prompt}"` with `stdin=asyncio.subprocess.DEVNULL`. Do **not** switch back to piping prompts over `stdin` with a placeholder string (in `agy 1.6.0`, `-p`/`--print` ignores `stdin`).
   - Keep `cli_output_format` configurable (`"stream-json"` default for live step streaming, `"json"` supported, overridable via `SQUAD_CLI_OUTPUT_FORMAT`).
   - Keep the Windows >24 KB `.squad/.scratch/` file fallback and `finally:` cleanup.
6. **Recursion guard:** Always inject `SQUAD_SUBAGENT_ACTIVE=1` and increment `SQUAD_ROUTER_DEPTH` in child worker processes, and keep all router name variants excluded in `mcp_discovery.py`.
7. **Dev Container `uv` feature:** Always use `ghcr.io/mvisosky/devcontainer-features/uv:0` in examples (never `ghcr.io/va-h/devcontainers-features/uv:1`).
8. **Never touch `.squad/casting/*`:** Those files are checksummed by Copilot Squad.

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

# Strict Antigravity plugin validation
agy plugin validate --strict .
```
