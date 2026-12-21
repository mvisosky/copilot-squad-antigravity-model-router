---
name: squad-routing-setup
description: Bootstraps and verifies squad-model-router for any Copilot Squad repository on Google Antigravity, including universal .squad/routing.json with ACP permission policies, automatic .squad/team.md member discovery, and patching .agents/agents/squad.md.
---

# Squad Routing Setup

Use this skill when setting up `squad-model-router` in a new, blank-slate, or upgraded Copilot Squad repository on **Google Antigravity App (Desktop / IDE)** or **Google Antigravity CLI (`agy`)**.

> **Note:** Both App and CLI share this plugin, rules, skills, hooks, and MCP config. `squad-model-router` uses a single unified **Agent Client Protocol (`agy acp --stdio`)** backend supporting Google AI subscription (`agy login`), `GEMINI_API_KEY`, and Vertex AI ADC. You never start `agy acp` manually — the router spawns and terminates an ephemeral ACP subprocess per specialist call.

## Quick Setup (Recommended)

Run the all-in-one bootstrap script from the target Squad repository root:

```bash
node <plugin-dir>/scripts/bootstrap-squad-repo.mjs
```

It automatically:
1. Creates `.squad/routing.json` from the universal template (`"backend": "acp"`, `stream_logs: true`, default `permissions` policy, `default` + built-ins `scribe`, `ralph`, `rai`, `fact-checker`).
2. Reads `.squad/team.md`'s `## Members` table and adds role-based starting routes for every cast member (skipping `@copilot` and human rows) without overwriting existing entries.
3. Adds `.squad/logs/` to `.gitignore` if missing.
4. Patches `.agents/agents/squad.md` (frontmatter + dispatch adapter).
5. Leaves global `squad_state` registration skipped by default because ACP attaches `squad_state` inline via `session/new` `mcpServers` (pass `--register-mcp` only if you also want it registered globally for standalone `agy` sessions).

*(Pass `--sync-members` after casting new members manually, `--if-agy-present` inside Dev Container `postCreateCommand` scripts, `--register-mcp` to also register `squad_state` globally, or `--dry-run` to preview.)*

## Lifecycle Automation (Zero Chicken-and-Egg)

The plugin's `PostToolUse` hook automatically runs on `squad init`, `squad cast`, `squad client sync`, and `squad upgrade`:
- **`squad init`** → creates universal `.squad/routing.json` and patches `.agents/agents/squad.md`.
- **`squad cast` / `squad client sync`** → appends newly cast members from `.squad/team.md` with role-based defaults without overwriting customizations.
- **`squad upgrade`** → re-applies the `.agents/agents/squad.md` frontmatter and dispatch adapter patch.

If a member is ever invoked before syncing, `squad-model-router` gracefully falls back to `"default"` (`gemini-4-hydrogen` / `MEDIUM`).

## Permissions & Security

Specialists run without `--dangerously-skip-permissions`. Every tool call is gated via ACP `session/request_permission` against `.squad/routing.json`'s `"permissions"` object (optionally overridden per member under `members.<name>.permissions`):
- **`mode`:** `"policy"` (default), `"read_only"`, or `"allow_all"` (nested recursion is always denied).
- **Protected paths:** `.squad/casting/**`, `**/.env*`, `**/.ssh/**`, `**/.gemini/**`, `**/.git-credentials`, `**/.aws/**`, `**/.kube/**`.
- **Denied command patterns:** blocks `curl`, `wget`, `nc`/`ncat`, `Invoke-WebRequest`/`irm`, `printenv`/`env`, and credential path references.
- **MCP discovery & auto-approval:** Before `session/new`, `mcp_discovery.py` attaches non-router MCP servers in precedence order (`.agents/agents/squad.md` frontmatter → `.agents/mcp_config.json` → `.mcp.json` → `.agents/plugins/*/mcp_config.json`, expanding `${PLUGIN_ROOT}`) and excludes all `squad_*_router` variants. Discovered non-router MCP tools (including `squad_state`) are auto-allowed even in `"read_only"` mode. Because workers launch with `--include-default-customizations=false`, global Antigravity plugins/MCPs are not inherited — declare extra specialist MCP servers in those workspace configs.
- **Optional OS sandbox:** set `"acp_sandbox": true` (or `SQUAD_ACP_SANDBOX=1`) when running on a host or Dev Container Option 2 that permits Linux namespaces.
- **Conversation cleanup:** `"cleanup_conversations"` defaults to `true` (`"always"`), running `agy conversations clean --yes <session_id>` after each specialist exits so ephemeral runs do not accumulate in `agy conversations list`. Set to `"on_success"` to keep failed runs for debugging, or `false` (`"never"`) to retain all (overridable via `SQUAD_CLEANUP_CONVERSATIONS`).
- **Long-running specialists (`mcp_wait_slice_seconds` & `idle_timeout_seconds`):** Wait slices default to `120` seconds (`SQUAD_MCP_WAIT_SLICE_SECONDS`), returning `status=running` with a `run_id` before Antigravity's `180s` MCP tool-call ceiling so the coordinator can call `wait_squad_agent(run_id)` until completion (up to `timeout_seconds`) or `cancel_squad_agent(run_id)` to abort. The idle watchdog defaults to `180` seconds (`0` / `null` disables; `SQUAD_IDLE_TIMEOUT_SECONDS`) and aborts stalled runs that emit no stdout activity.

## Manual Step-by-Step Setup

1. **Ensure Squad is initialized:**
   ```bash
   npx squad init --client antigravity
   ```
2. **Create or sync `.squad/routing.json`:**
   ```bash
   node <plugin-dir>/scripts/sync-routing-members.mjs
   ```
   See `<plugin-dir>/examples/routing/routing.example.json` for a complete custom-cast example.
3. **Patch `.agents/agents/squad.md` (frontmatter + dispatch adapter):**
   ```bash
   node <plugin-dir>/scripts/patch-squad-adapter.mjs
   node <plugin-dir>/scripts/patch-squad-adapter.mjs --check
   ```
4. *(Optional)* **Update specialist charters:**
   Replace model notes in `.squad/agents/<member>/charter.md` using `templates/charter-model-section.md` so charters point to `.squad/routing.json`. Never edit `.squad/casting/*`.
5. **Verify auth, model slugs, plugin, and ACP support:**
   ```bash
   agy login --status
   agy models
   agy plugin list
   agy acp --help
   ```

## Uninstall & Revert

Uninstall or disable `squad-model-router` **before** reverting `.agents/agents/squad.md` (or running `squad upgrade` / `squad client sync`) so the `PostToolUse` hook does not re-patch `squad.md`:

```bash
node <plugin-dir>/scripts/uninstall-squad-repo.mjs --uninstall-plugin
```

Common flags: `--dry-run`, `--keep-routing`, `--keep-logs`, `--keep-gitignore`, `--remove-mcp`, `--if-agy-present`, and `--repo <dir>`.
