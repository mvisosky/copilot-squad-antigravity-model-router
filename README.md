# Copilot Squad Antigravity Model Router

A **Google Antigravity Native Plugin** that replaces Copilot Squad's default `invoke_subagent` (`self`) dispatch with a `uvx`-installable Python MCP server (`squad-model-router`). Every Squad specialist runs in a clean context on a hard-pinned Gemini model and thinking/effort level defined in `.squad/routing.json`.

Works **out of the box with a Google AI subscription** (`agy --print`, zero API key required), with optional support for the `google-antigravity` Python SDK (`GEMINI_API_KEY` or Vertex AI ADC).

> **Compatibility — Antigravity App & CLI:** This plugin works with **both Google Antigravity App (Desktop / IDE) and Google Antigravity CLI (`agy`)**. Both share the same plugin directories (`~/.gemini/config/plugins/` and `.agents/plugins/`), rules, skills, hooks, and MCP config.
>
> **Note for Antigravity App users:** Under the default `"backend": "cli"`, dispatched specialists are executed via headless `agy --print` subprocesses, so the `agy` CLI must still be installed on `PATH`, signed in (`agy login`), and have `squad_state` registered globally (`scripts/register-squad-mcp.mjs`). If you prefer not to install the `agy` CLI, switch `.squad/routing.json` to `"backend": "sdk"` with `GEMINI_API_KEY` or Vertex AI ADC.

## Why Is This Useful?

Out of the box, Copilot Squad on Google Antigravity dispatches specialists through Antigravity's built-in `invoke_subagent` (`self`) tool — which forces **every** team member to inherit the coordinator's single session model and effort level.

That creates a trade-off you shouldn't have to make: running everything on a flagship model burns quota and latency on lightweight bookkeeping (like Scribe or quick test checks), while running everything on a fast model under-powers architecture reviews and complex implementation.

This plugin solves that by giving each Squad specialist its own pinned Gemini model and thinking level:

- **Per-member model & thinking-level pinning:** Every cast member in `.squad/routing.json` runs on its own explicit Gemini model and effort tier (`LOW`, `MEDIUM`, `HIGH`, `XHIGH`), with per-call overrides when a specific task warrants escalation and automatic `HIGH` clamping for `gemini-4-carbon`.
- **Right-sized quality, speed, and quota:** Reserve deep reasoning models (`gemini-4-carbon`) for architecture and review, high-accuracy coding models (`gemini-4-neon`) for core implementation, reliable execution models (`gemini-4-hydrogen`) for ops/infra, and fast low-latency models (`gemini-helium`) for QA loops and Scribe bookkeeping.
- **Uses your Google AI subscription out of the box:** Dispatches via headless `agy --print` with zero `GEMINI_API_KEY` required, while still supporting an optional `google-antigravity` SDK backend for API key or Vertex AI ADC setups.
- **Clean context, concurrency, and guardrails:** Gives every specialist a fresh context (charter + `.squad/decisions.md` + task), supports safe concurrent dispatch, blocks nested subagent recursion (`SQUAD_SUBAGENT_ACTIVE=1`), records live two-phase JSONL audit logs (`.squad/logs/routing-audit.jsonl`), auto-discovers cast members from `.squad/team.md`, and preserves patches across `squad upgrade` via a `PostToolUse` hook.

```mermaid
flowchart LR
    subgraph Before["Default Squad on Antigravity (invoke_subagent)"]
        C1["Squad Coordinator"] --> I1["invoke_subagent (self)"]
        I1 --> S1["All Specialists - Single Inherited Model & Effort"]
    end

    subgraph After["With squad-model-router (MCP)"]
        C2["Squad Coordinator"] --> R["run_squad_agent (.squad/routing.json)"]
        R --> A["Lead / Architect - gemini-4-carbon (HIGH)"]
        R --> B["Backend / Frontend - gemini-4-neon (HIGH / XHIGH)"]
        R --> D["DevOps / Infra - gemini-4-hydrogen (HIGH)"]
        R --> Q["QA / Scribe - gemini-helium (MEDIUM / LOW)"]
    end
```

### Why Not Just Charter Model Notes + `ModelTierConfig`?

You *can* approximate per-member routing natively using `.squad/agents/<member>/charter.md` model notes and Antigravity's `ModelTierConfig` aliases, but with real trade-offs:

- **Coarse, server-managed tiers:** `ModelTierConfig` exposes broad aliases (`inherit`, `flash_lite`, `flash`, `pro`) rather than letting you pin exact model families (`gemini-4-carbon`, `gemini-4-neon`, `gemini-4-hydrogen`, `gemini-helium`) and effort tiers (`LOW`, `MEDIUM`, `HIGH`, `XHIGH`) independently — and the underlying mappings behind `flash` / `pro` can change across Antigravity releases.
- **Soft vs. hard enforcement:** Squad's Antigravity client generates only a single `.agents/agents/squad.md` coordinator (not per-member `.agents/agents/<member>.md` files), so charter `## Model` sections are only soft prompt guidance. Even where `invoke_subagent` exposes explicit model display names, its built-in instructions default to `"inherit"` unless the user explicitly asks otherwise.
- **No routing guardrails or audit trail:** Native `invoke_subagent` / `ModelTierConfig` offers no deterministic `.squad/routing.json`, no automatic `gemini-4-carbon` `HIGH` clamping, no `.squad/logs/routing-audit.jsonl` or live per-run `stream-json` logs, and no optional SDK / Vertex AI backend.

## How It Works

```mermaid
sequenceDiagram
    participant Coord as Squad Coordinator
    participant Router as squad-model-router (MCP)
    participant Logs as .squad/logs/
    participant Worker as Specialist (agy --print / SDK)
    participant State as squad_state MCP

    Coord->>Coord: Announce pinned model & thinking level
    Coord->>Router: run_squad_agent(member, task, decisions)
    Router->>Router: Resolve routing.json + Carbon HIGH cap
    Router->>Router: Assemble prompt (charter.md + decisions)
    Router->>Logs: Append "started" event (routing-audit.jsonl)
    Router->>Worker: Spawn with SQUAD_SUBAGENT_ACTIVE=1

    loop stream-json mode (default)
        Worker-->>Router: NDJSON event (init / step_update / result)
        Router-->>Logs: Flush raw event (runs/<run_id>-<member>.jsonl)
        Router-->>Coord: Live milestone via ctx.info / stderr
    end

    Worker->>State: squad_state_* / squad_decide
    State-->>Worker: Persisted to configured StorageProvider
    Worker-->>Router: Final response + usage + conversation_id
    Router->>Logs: Append "completed" event (routing-audit.jsonl)
    Router-->>Coord: Routing header + specialist response
```

---

## Prerequisites

- **Google Antigravity CLI (`agy`)** — signed in via `agy login` (verify with `agy login --status`).
- **`uv` / `uvx`** — used to launch the Python MCP server without polluting your system Python.
- **Node.js 20+** — runs the setup, patching, and portable launcher scripts.
- **Copilot Squad** initialized with Antigravity support (`npx squad init --client antigravity`).

---

## Quick Start

### 1. Install the Plugin

From GitHub:

```bash
agy plugin install https://github.com/mvisosky/copilot-squad-antigravity-model-router
```

Or from a local clone:

```bash
git clone https://github.com/mvisosky/copilot-squad-antigravity-model-router
agy plugin validate --strict ./copilot-squad-antigravity-model-router
agy plugin install ./copilot-squad-antigravity-model-router
```

Verify installation:

```bash
agy plugin list
```

### 2. Bootstrap Your Squad Repository

From the root of any Copilot Squad repository:

```bash
# macOS / Linux / Dev Container
node ~/.gemini/config/plugins/squad-model-router/scripts/bootstrap-squad-repo.mjs
```

```powershell
# Windows PowerShell
node "$env:USERPROFILE\.gemini\config\plugins\squad-model-router\scripts\bootstrap-squad-repo.mjs"
```

That single script:
1. Verifies `.squad/` and `.agents/agents/squad.md` exist.
2. Creates `.squad/routing.json` from the universal `templates/routing.default.json` (if absent) and appends role-based starting routes for every cast member discovered in `.squad/team.md` (never overwriting existing entries).
3. Adds `.squad/logs/` and `.squad/.scratch/` to `.gitignore` if missing.
4. Patches `.agents/agents/squad.md` (both YAML frontmatter **and** `## Dispatch adapter: Google Antigravity`).
5. Registers `squad_state` globally via `agy mcp add` so headless `agy --print` workers have full access to `squad_state_*` and `squad_decide`.

*(Optional flags: `--sync-members`, `--dry-run`, `--if-agy-present`, `--skip-mcp`, `--repo <dir>`.)*

---

## Usage in Antigravity App (Desktop / IDE)

> Under the default `"backend": "cli"`, specialists still execute via headless `agy --print`, so make sure `agy` is installed on `PATH`, authenticated (`agy login --status`), and has `squad_state` registered globally (`agy mcp list`). To avoid requiring the `agy` CLI, use `"backend": "sdk"` instead.

1. Open **Customizations / Plugins** (or click `[squad-model-router](customization://squad-model-router)`) and confirm it is **enabled** with `1 skill`, `1 rule`, `1 hook`, and `1 MCP server`.
   *(If you just installed it, reload the window or restart the app so the UI picks up the MCP server.)*
2. Open **Additional Options (`...`) > MCP Servers** and confirm `router` is connected and exposes `run_squad_agent`.
3. Open a Squad repository that has been bootstrapped (see Quick Start above).
4. Start a conversation with the **Squad** coordinator agent (selecting `squad` in the agent selector).
5. When the coordinator dispatches specialists, you will see:
   - A pre-spawn acknowledgment in chat naming each specialist's pinned model and thinking level (e.g., `Launching Backend (gemini-4-neon / HIGH) to ...`).
   - Live MCP `ctx.info` / progress updates during execution.
   - Completed header lines on every returned specialist result: `[squad-model-router | member=backend | backend=cli | model=gemini-4-neon | thinking=HIGH]`.

---

## Usage in Antigravity CLI (`agy`)

### Verify Environment

```bash
agy login --status   # Confirm active Google OAuth / subscription session
agy models           # Confirm available Gemini model slugs & effort tiers
agy plugin list      # Confirm squad-model-router is enabled
agy mcp list         # Confirm squad_state is registered globally
```

> **Note:** `agy mcp list` only shows standalone MCP servers added via `agy mcp add` (like `squad_state`). Plugin-bundled MCP servers appear under `agy plugin list`.

### Run Squad

```bash
cd /path/to/your-squad-repo
agy --agent squad
```

### Monitor Live Model Routing

Tail `.squad/logs/routing-audit.jsonl` in a second terminal:

```bash
# macOS / Linux / Dev Container
tail -f .squad/logs/routing-audit.jsonl
```

```powershell
# Windows PowerShell
Get-Content .squad\logs\routing-audit.jsonl -Wait
```

Each invocation emits **two** JSONL records sharing the same `run_id` (plus `blocked` records if nested dispatch is attempted):

```json
{"timestamp":"...","event":"started","run_id":"a1b2c3d4e5f6","backend":"cli","cli_output_format":"stream-json","stream_log":".squad/logs/runs/a1b2c3d4e5f6-backend.jsonl","member":"backend","model":"gemini-4-neon","thinking":"HIGH","clamped_from":null,"used_fallback":false,"status":"running"}
{"timestamp":"...","event":"completed","run_id":"a1b2c3d4e5f6","backend":"cli","cli_output_format":"stream-json","stream_log":".squad/logs/runs/a1b2c3d4e5f6-backend.jsonl","member":"backend","model":"gemini-4-neon","thinking":"HIGH","clamped_from":null,"used_fallback":false,"status":"ok","duration_ms":14210,"conversation_id":"...","usage":{"input_tokens":1200,"output_tokens":450}}
```

### Live Subagent Streaming (`cli_output_format`)

The `"cli"` backend defaults to **`"stream-json"`** so you can watch each specialist's live step/tool transitions while it runs:

- **Per-run raw NDJSON stream log:** `.squad/logs/runs/<run_id>-<member>.jsonl` (referenced by `"stream_log"` in `routing-audit.jsonl`). Tail it live while a specialist is working:
  ```bash
  tail -f .squad/logs/runs/<run_id>-<member>.jsonl
  ```
- **Live MCP & stderr milestones:** Deduplicated `init`, `step <idx> [<step_type>] <state>`, and `result` summaries are emitted via FastMCP `ctx.info` and MCP `stderr`.
- **Switch back to quiet single-envelope `"json"` mode** either in `.squad/routing.json`:
  ```json
  "cli_output_format": "json"
  ```
  or via the environment variable `SQUAD_CLI_OUTPUT_FORMAT=json` (takes precedence over `routing.json`).

---

## Required & Recommended Modifications to Copilot Squad Repositories

| File | Required? | Managed By | What Changes |
|---|---|---|---|
| `.squad/routing.json` | **Required** | `bootstrap-squad-repo.mjs` (or copy from `templates/routing.default.json`) | Defines `"backend"` (`"cli"` or `"sdk"`), `timeout_seconds`, `model_caps`, `default`, and per-member pinned model + thinking level. |
| `.agents/agents/squad.md` | **Required** | `scripts/patch-squad-adapter.mjs` (auto-reapplied by `PostToolUse` hook after `squad upgrade` / `squad client sync`) | Patches **YAML frontmatter** (adds `inheritMcp: true`, `inheritCustomizations: true`, strips `invoke_subagent` and `call_mcp_tool` from `tools:`, attaches portable `squad_model_router` under `mcpServers:`) and replaces **`## Dispatch adapter: Google Antigravity`**. |
| Global `squad_state` MCP | **Required** (for `"cli"` backend) | `scripts/register-squad-mcp.mjs` | Runs `agy mcp add squad_state -- node -e ... .squad/squad.mjs state-mcp` so headless `agy --print` workers retain `squad_state_*` and `squad_decide`. |
| `.gitignore` | **Recommended** | `bootstrap-squad-repo.mjs` | Adds `.squad/logs/` and `.squad/.scratch/`. |
| `.squad/agents/<member>/charter.md` | Optional | Manual (see `templates/charter-model-section.md`) | Updates `## Model` notes to reference `.squad/routing.json` so humans and agents see a single source of truth. |
| `.squad/casting/*` | **Do NOT edit** | Squad CLI | Checksummed pair (`registry.json`, `history.json`, `registry-history.commit.json`); manual edits break `squad upgrade`. |

### Exact `.agents/agents/squad.md` Frontmatter Changes

`scripts/patch-squad-adapter.mjs` updates the frontmatter to look like:

```yaml
---
name: squad
description: "Squad coordinator: routes work to a team of specialist agents and keeps shared team state consistent via the squad_state MCP backend."
mainAgent: true
subagent: true
inheritMcp: true
inheritCustomizations: true
tools: [view_file, write_to_file, replace_file_content, grep_search, list_dir, run_command]
mcpServers:
  - name: squad_state
    command: "node"
    args: ["-e", "...", ".squad/squad.mjs", "state-mcp"]
  - name: squad_model_router
    command: "node"
    args: ["-e", "..."]
---
```

The `squad_model_router` launcher uses a **cross-platform portable `node -e` script** that finds the plugin's `router/` directory in either `.agents/plugins/` or `~/.gemini/config/plugins/` and spawns `uvx --from <routerDir> squad-model-router`. No machine-specific or OS-specific absolute paths are committed to git.

### State Backends, Storage Providers & Linked Teams

`squad-model-router` is compatible with Squad's pluggable `StorageProvider` and `stateBackend` options (`local`, `orphan`, `two-layer`, `sqlite`, or custom cloud providers) as well as linked team repositories (`teamRoot` in `.squad/config.json`):

- **Runtime state & decisions:** Because `squad_state` is registered globally, all specialist reads/writes (`squad_state_*`, `squad_decide`, Scribe merges, Rai/Fact-Checker audit trails) flow through Squad's configured backend automatically.
- **Non-local state backends (`orphan`, `two-layer`, `sqlite`, custom):** When `.squad/config.json` sets `stateBackend` to anything other than `"local"` (or `SQUAD_STATE_BACKEND` is set), the router does **not** assume `.squad/decisions.md` exists in the working tree — it explicitly instructs each specialist to call `squad_state_read("decisions.md")` before starting work.
- **Linked teams (`teamRoot`):** When `.squad/config.json` sets `teamRoot` (e.g., `"../shared-team"`), both prompt assembly (`charter.md`) and `sync-routing-members.mjs` (`team.md`) resolve static team files from the linked team's `.squad/` directory while keeping project-local `.squad/routing.json` and `.squad/logs/routing-audit.jsonl` in the app repo.

### Upgrade & Lifecycle Persistence

This plugin's `hooks.json` registers a `PostToolUse` hook matching `run_command`. It automatically handles all Squad lifecycle stages (so there is no chicken-and-egg problem on blank-slate repos):

1. **Blank-slate container boot:** `postCreateCommand` skips repo bootstrapping cleanly if `.agents/agents/squad.md` does not exist yet.
2. **`squad init`:** Creates universal `.squad/routing.json` (`default` + built-ins) and patches `.agents/agents/squad.md`.
3. **`squad cast` / `squad client sync`:** Reads `.squad/team.md` and appends only newly cast members with role-based starting routes into `.squad/routing.json` without overwriting existing entries.
4. **`squad upgrade`:** Re-applies the `.agents/agents/squad.md` frontmatter and dispatch adapter patch.

```mermaid
flowchart TD
    Boot["Dev Container / Machine Setup"] --> Install["Install squad-model-router plugin"]
    Install --> Check{"Is .agents/agents/squad.md present?"}
    Check -- "No (blank slate)" --> Skip["Skip repo bootstrap cleanly"]
    Check -- "Yes (existing Squad)" --> Bootstrap["Run bootstrap-squad-repo.mjs"]

    Skip --> Init["User runs squad init --client antigravity"]
    Init --> Hook1["PostToolUse hook fires"]
    Hook1 --> Defaults["Create universal routing.json (default + 4 built-ins) & patch squad.md"]

    Defaults --> Cast["User / Init Mode runs squad cast + client sync"]
    Bootstrap --> Cast
    Cast --> Hook2["PostToolUse hook syncs team.md"]
    Hook2 --> Sync["Append new cast members by role (preserve customizations)"]

    Sync --> Upgrade["Later: squad upgrade"]
    Upgrade --> Hook3["PostToolUse hook re-patches squad.md"]
```

If you run `squad init` or `squad cast` manually in a terminal (outside agent hooks), catch up anytime with:

```bash
node ~/.gemini/config/plugins/squad-model-router/scripts/bootstrap-squad-repo.mjs --sync-members
# or just sync newly cast members:
node ~/.gemini/config/plugins/squad-model-router/scripts/sync-routing-members.mjs
```

And verify the `squad.md` patch at any time:

```bash
node ~/.gemini/config/plugins/squad-model-router/scripts/patch-squad-adapter.mjs --check
```

---

## Universal Defaults & Automatic Team Discovery

Because every Squad repository casts its own team names and roles, `templates/routing.default.json` stays completely **team-agnostic** — it ships only `"default"` and the 4 universal built-in Squad support agents:

| Entry | Model Slug | Default Thinking | Cap | Purpose |
|---|---|---|---|---|
| `scribe` | `gemini-helium` | `LOW` | `XHIGH` | Built-in durable decision merger & bookkeeping |
| `ralph` | `gemini-4-hydrogen` | `MEDIUM` | `XHIGH` | Built-in work monitor |
| `rai` | `gemini-4-carbon` | `HIGH` | `HIGH` *(clamped if `XHIGH` requested)* | Built-in Responsible AI reviewer |
| `fact-checker` | `gemini-4-carbon` | `HIGH` | `HIGH` *(clamped if `XHIGH` requested)* | Built-in devil's advocate & verification agent |
| `default` | `gemini-4-hydrogen` | `MEDIUM` | `XHIGH` | Graceful fallback for any unlisted/newly cast member |

### Automatic Role-Based Mapping (`.squad/team.md` → `.squad/routing.json`)

When `scripts/sync-routing-members.mjs` (or `bootstrap-squad-repo.mjs`, or the `PostToolUse` hook on `squad cast` / `squad client sync`) reads your repo's `.squad/team.md` `## Members` table, it skips `@copilot` and human-only rows and assigns starting routes by role (never overwriting existing entries you've customized):

| Role Keywords in `team.md` | Starting Model | Starting Thinking |
|---|---|---|
| `architect`, `lead`, `principal`, `staff`, `security`, `reviewer` | `gemini-4-carbon` | `HIGH` *(clamped to `HIGH` max)* |
| `backend`, `frontend`, `full-stack`, `engineer`, `developer`, `mobile`, `api`, `data`, `ml` | `gemini-4-neon` | `HIGH` *(supports `XHIGH` override)* |
| `devops`, `sre`, `infrastructure`, `platform`, `cloud`, `release`, `ci`, `ops` | `gemini-4-hydrogen` | `HIGH` |
| `qa`, `tester`, `testing`, `sdet`, `quality`, `verification` | `gemini-helium` | `MEDIUM` |
| `docs`, `documentation`, `writer`, `devrel`, `scribe`, `changelog` | `gemini-helium` | `LOW` |
| Anything else | `default.model` (`gemini-4-hydrogen`) | `default.thinking` (`MEDIUM`) |

See [`examples/routing/routing.example.json`](./examples/routing/routing.example.json) for a full custom-cast example (`ripley`, `dallas`, `parker`, `lambert` + built-ins).

### Per-Call Overrides & Carbon Clamping

The coordinator can pass `model_override` and/or `thinking_override` (`LOW`, `MEDIUM`, `HIGH`, `XHIGH`) to `run_squad_agent` for temporary escalation or downgrading. Because `gemini-4-carbon` only supports up to `HIGH`, requesting `XHIGH` on Carbon is automatically clamped to `HIGH` and logged (`"clamped_from": "XHIGH"`).

---

## Dev Container Integration

Ready-to-use templates live in [`examples/devcontainer/`](./examples/devcontainer/):

- `devcontainer.json` — **Option 1 (default):** disables `agy`'s nested Linux terminal sandbox inside Docker (`enableTerminalSandbox: false`), keeping Docker's default seccomp boundary intact.
- `devcontainer.sandbox-enabled.json` — **Option 2:** grants `SYS_ADMIN` and relaxes seccomp/AppArmor so `agy`'s inner sandbox can run inside the container.

See [`examples/devcontainer/README.md`](./examples/devcontainer/README.md) for security trade-offs and customization notes.

---

## Choosing a Backend (`"cli"` vs. `"sdk"`)

The top-level `"backend"` field in `.squad/routing.json` is the **sole deterministic switch** between backends (defaults to `"cli"` if omitted). The router **never** auto-detects or silently falls back between `"cli"` and `"sdk"` — if `agy` is missing in `"cli"` mode or `google-antigravity` is missing in `"sdk"` mode, it raises an explicit error so you never accidentally switch auth or billing paths.

| | `"cli"` *(default)* | `"sdk"` *(optional)* |
|---|---|---|
| **Auth / Billing** | Google AI subscription (`agy login`) | `GEMINI_API_KEY` or Vertex AI ADC |
| **Requires `agy` CLI?** | Yes (on `PATH`) | No |
| **Live `stream-json` logs** | Yes (`.squad/logs/runs/<run_id>-<member>.jsonl`) | No (returns final output + audit summary) |
| **How `squad_state` attaches** | Globally registered (`agy mcp add squad_state ...`) | Discovered & attached directly from workspace configs |
| **Best for** | Local dev, Dev Containers, subscription usage | CI/CD, API-key / Vertex AI, or App-only setups without `agy` CLI |

### Switching to `"sdk"`

1. Set `"backend": "sdk"` in `.squad/routing.json`.
2. Add `"--with", "google-antigravity"` before `"squad-model-router"` in `mcp_config.json` (and update the portable launcher in `scripts/patch-squad-adapter.mjs` if using `.agents/agents/squad.md`).
3. Configure SDK authentication (precedence):
   - **`GEMINI_API_KEY` set** (and `GOOGLE_GENAI_USE_VERTEXAI` ≠ `"1"`) → Gemini Developer API (`vertex=False`).
   - **`GEMINI_API_KEY` unset** or **`GOOGLE_GENAI_USE_VERTEXAI=1`** → Google Cloud Vertex AI Application Default Credentials (`vertex=True`, e.g., `gcloud auth application-default login`).

The SDK backend automatically attaches discovered MCP servers (`squad_state`, etc.) while excluding all `squad_*_router` variants to prevent recursion.

---

## Uninstall & Revert

> **Order matters:** Uninstall or disable the `squad-model-router` plugin **before** restoring `.agents/agents/squad.md` (or running `npx squad upgrade --client antigravity` / `squad client sync`). Otherwise the plugin's `PostToolUse` hook will automatically re-patch `squad.md`.

### One-Command Revert (Recommended)

From the root of the target Squad repository:

```bash
# macOS / Linux / Dev Container (uninstalled plugin first, then reverts repo)
node ~/.gemini/config/plugins/squad-model-router/scripts/uninstall-squad-repo.mjs --uninstall-plugin
```

```powershell
# Windows PowerShell
node "$env:USERPROFILE\.gemini\config\plugins\squad-model-router\scripts\uninstall-squad-repo.mjs" --uninstall-plugin
```

Optional flags:

| Flag | Behavior |
|---|---|
| `--dry-run` | Print planned actions without modifying files or running destructive `agy` commands. |
| `--uninstall-plugin` | Run `agy plugin uninstall <name>` first, before reverting `.agents/agents/squad.md`. |
| `--keep-routing` | Preserve `.squad/routing.json`. |
| `--keep-logs` | Preserve `.squad/logs/` and `.squad/.scratch/`. |
| `--keep-gitignore` | Leave `.gitignore` untouched. |
| `--remove-mcp` | Also run `agy mcp remove squad_state` if registered globally (kept by default since it is harmless and may be shared across Squad repos). |
| `--if-agy-present` | Skip `agy` CLI steps cleanly (exit `0`) when `agy` is not on `PATH`. |
| `--repo <dir>` | Explicit target repository root override (default: cwd). |

### Manual Step-by-Step Revert

1. **Uninstall the plugin first** (stops the MCP server, rules, and `PostToolUse` hook):
   ```bash
   agy plugin uninstall squad-model-router
   ```
   *(If installed workspace-locally, delete `.agents/plugins/squad-model-router/`.)*
2. **Restore stock `.agents/agents/squad.md`:**
   ```bash
   npx squad upgrade --client antigravity
   # or if Squad was already committed before bootstrapping:
   git checkout -- .agents/agents/squad.md
   ```
3. **Remove repo-local router artifacts:**
   - Delete `.squad/routing.json`, `.squad/logs/`, and `.squad/.scratch/`.
   - Remove the `# Squad model router runtime artifacts`, `.squad/logs/`, and `.squad/.scratch/` lines from `.gitignore`.
4. **Optional cleanup:**
   - Run `agy mcp remove squad_state` if you no longer need `squad_state` registered globally.
   - If you updated `## Model` notes in any `.squad/agents/*/charter.md`, revert those manually if desired.
   - Leave `"enableTerminalSandbox": false` in `~/.gemini/antigravity-cli/settings.json` if you still run `agy` inside Docker Dev Containers without `SYS_ADMIN`.

---

## Repository Structure

```text
copilot-squad-antigravity-model-router/
├── plugin.json                              # Strict Antigravity Native Plugin manifest
├── mcp_config.json                          # Bundled stdio MCP server ("router")
├── hooks.json                               # PostToolUse persistence hook
├── CONTRIBUTING.md                          # Contributor / coding agent guide
├── README.md
├── rules/
│   └── AGENTS.md                            # Always-on coordinator routing rules
├── skills/
│   └── squad-routing-setup/
│       └── SKILL.md                         # On-demand setup runbook skill
├── scripts/
│   ├── bootstrap-squad-repo.mjs             # All-in-one target repo bootstrapper
│   ├── sync-routing-members.mjs             # Discovers .squad/team.md members → routing.json
│   ├── patch-squad-adapter.mjs              # Idempotent squad.md frontmatter + adapter patcher
│   ├── register-squad-mcp.mjs               # Global squad_state registration via agy mcp add
│   ├── configure-agy-settings.mjs           # Sets enableTerminalSandbox=false safely
│   ├── install-router-plugin.mjs            # Idempotent plugin installer / updater (--force)
│   └── uninstall-squad-repo.mjs             # Cleanly uninstalls plugin & reverts repo
├── templates/
│   ├── routing.default.json                 # Universal starter (default + 4 built-ins)
│   ├── antigravity-dispatch-adapter.md      # Dispatch adapter block for squad.md
│   └── charter-model-section.md             # Snippet for charter ## Model sections
├── examples/
│   ├── routing/
│   │   └── routing.example.json             # Full custom-cast routing example
│   └── devcontainer/
│       ├── devcontainer.json                # Option 1 (recommended)
│       ├── devcontainer.sandbox-enabled.json# Option 2 (nested sandbox enabled)
│       └── README.md
└── router/
    ├── pyproject.toml                       # uvx-installable Python package
    ├── src/squad_model_router/
    │   ├── __init__.py
    │   ├── audit.py                         # Async-safe JSONL audit logger
    │   ├── backends.py                      # cli (agy --print) & optional sdk backends
    │   ├── config.py                        # Routing loader, validator, Carbon cap clamp
    │   ├── mcp_discovery.py                 # MCP discovery for SDK backend (excludes routers)
    │   ├── prompt.py                        # Clean-context prompt assembler
    │   └── server.py                        # FastMCP stdio server (run_squad_agent)
    └── tests/
        ├── test_config.py
        ├── test_mcp_discovery.py
        └── test_server.py
```

---

## Development & Verification

```bash
# Run Python unit tests
uv run --directory router --extra dev pytest -v

# Syntax-check Node helper scripts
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

---

## Troubleshooting

| Error | Cause | Fix |
|---|---|---|
| `fork/exec /usr/local/bin/agy: operation not permitted` | Docker's default seccomp profile blocks `agy`'s nested Linux terminal sandbox. | Run `node scripts/configure-agy-settings.mjs` (Option 1) or use `examples/devcontainer/devcontainer.sandbox-enabled.json` (Option 2). |
| `tool run_squad_agent is not enabled for server ...` | `.agents/agents/squad.md` frontmatter is missing `inheritMcp: true` or `squad_model_router` under `mcpServers:`. | Run `node scripts/patch-squad-adapter.mjs` and restart `agy --agent squad`. |
| `unknown component: tool "call_mcp_tool" not found in registry` | `call_mcp_tool` was manually added to `tools:` in `squad.md`. | Re-run `node scripts/patch-squad-adapter.mjs` (strips `call_mcp_tool`; Antigravity auto-wires MCP tools from `mcpServers:`). |
| Dispatched specialist reports receiving only a placeholder prompt | Older plugin copy still using `agy -p` + `stdin`. | Update plugin (`node scripts/install-router-plugin.mjs --force`) and start a fresh `agy --agent squad` session. |
| `Nested subagent dispatch blocked (SQUAD_SUBAGENT_ACTIVE=1)` | A spawned specialist tried to delegate to another specialist. | Expected behavior — specialists must complete their assigned work directly. |
| `squad_state` tools missing in headless worker | `squad_state` is only in `squad.md` frontmatter, not registered globally. | Run `node scripts/register-squad-mcp.mjs` and confirm with `agy mcp list`. |
