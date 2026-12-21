# Copilot Squad Antigravity Model Router

A **Google Antigravity Native Plugin** that replaces Copilot Squad's default `invoke_subagent` (`self`) dispatch with a `uvx`-launched Python MCP server (`squad-model-router`). Each Squad specialist runs in an isolated, ephemeral **Agent Client Protocol (`agy acp --stdio`)** session on a hard-pinned Gemini model, thinking/effort level, and deterministic permission policy defined in `.squad/routing.json`.

Works out of the box with a **Google AI subscription** (`agy login`, no API key required), and natively supports **`GEMINI_API_KEY`** and **Vertex AI ADC** via `agy acp`.

> **App & CLI:** Works in both **Antigravity App (Desktop / IDE)** and **Antigravity CLI (`agy`)**. Both share the same plugin directories (`~/.gemini/config/plugins/` and `.agents/plugins/`), rules, skills, hooks, and MCP config. Because `squad-model-router` spawns `agy acp` subprocesses automatically, `agy` must be installed on `PATH` and signed in (you **never** start `agy acp` manually).

## Why?

Default Squad on Antigravity forces every specialist to inherit the coordinator's single session model and effort level. This plugin lets you match the model to the role while keeping policy-enforced tool gating (no `--dangerously-skip-permissions`) and honoring `agy`'s terminal sandbox wherever the environment supports it:

- **Hard-pinned routing:** Explicit Gemini model + effort (`LOW`, `MEDIUM`, `HIGH`, `XHIGH`) per cast member in `.squad/routing.json`, with per-call overrides and automatic `HIGH` clamping for `gemini-4-carbon`.
- **Policy-enforced permissions (no `--dangerously-skip-permissions`):** Every specialist tool call passes through ACP `session/request_permission` callbacks governed by `.squad/routing.json` — blocking exfiltration commands (`curl`, `wget`, `nc`, `env`, etc.), protected files (`.squad/casting/**`, `.env`, `~/.ssh`, `~/.gemini`), and `BypassSandbox: true`. Note that `policy.py` provides **application-layer guardrails** (regex/path filtering on tool arguments) and is **not** a substitute for an OS sandbox or container egress firewall when `enableTerminalSandbox` is disabled (see [Permissions, Security & Auth (ACP)](#permissions-security--auth-acp) and [Dev Containers](#dev-containers)).
- **All 3 auth modes in one backend:** `agy acp` handles Google AI subscription (`oauth-personal`), `GEMINI_API_KEY`, and Vertex AI ADC (`agent-platform`) without a separate Python SDK dependency.
- **Clean context, inline MCP & observability:** Fresh prompt per specialist (`charter.md` + decisions + task), inline `squad_state` MCP attachment via `session/new`, concurrent ephemeral ACP subprocesses, nested recursion blocking (`SQUAD_SUBAGENT_ACTIVE=1`), live NDJSON stream logs, and a `PostToolUse` hook that survives `squad upgrade`.

```mermaid
flowchart LR
    subgraph Before["Default Squad on Antigravity (invoke_subagent)"]
        C1["Squad Coordinator"] --> I1["invoke_subagent (self)"]
        I1 --> S1["All Specialists - Single Inherited Model & Effort"]
    end

    subgraph After["With squad-model-router (MCP + ACP)"]
        C2["Squad Coordinator"] --> R["run_squad_agent (.squad/routing.json)"]
        R --> A["Lead / Architect - gemini-4-carbon (HIGH)"]
        R --> B["Backend / Frontend - gemini-4-neon (HIGH / XHIGH)"]
        R --> D["DevOps / Infra - gemini-4-hydrogen (HIGH)"]
        R --> Q["QA / Scribe - gemini-helium (MEDIUM / LOW)"]
    end
```

### Why not charter notes + `ModelTierConfig`?

- **Coarse aliases:** `ModelTierConfig` only exposes server-managed tiers (`inherit`, `flash_lite`, `flash`, `pro`), not exact model families and effort levels.
- **Soft guidance only:** Squad emits a single `.agents/agents/squad.md` coordinator, so charter `## Model` notes aren't enforced; `invoke_subagent` defaults to `"inherit"`.
- **Missing guardrails:** No deterministic `.squad/routing.json`, ACP permission policy gate, Carbon `HIGH` clamping, or audit/stream logs.

## Verification Status

This plugin is currently live-tested in one primary environment, with broader logic covered by automated unit tests:

- **Live end-to-end verified:** **Copilot Squad 2.0** inside a Linux Dev Container (Option 1: `enableTerminalSandbox: false`), `agy --agent squad` CLI, Google AI subscription auth (`agy login`), and Squad's `local` state backend (ACP dispatch, pinned models/thinking levels, `session/request_permission` gating, inline `squad_state` MCP attachment, and audit/stream logs).
- **Unit & manifest tested (simulated ACP):** Routing resolution, Carbon `HIGH` clamping, permission policy evaluation, MCP discovery, wait-slice/cancel/idle-watchdog handling, and MCP `roots/list` fallback are verified via `pytest` against a fake ACP subprocess and `agy plugin validate --strict`.
- **Supported by design, not yet live-verified:** Antigravity App (Desktop / IDE), native Windows and macOS hosts, Dev Container Option 2 (`--sandbox` / `SYS_ADMIN`), `GEMINI_API_KEY` / Vertex AI ADC auth, and non-local Squad `stateBackend` / linked `teamRoot` repos.

## Prerequisites

- **Google Antigravity CLI (`agy`)** — signed in via `agy login` (verify with `agy login --status`).
- **`uv` / `uvx`** — used to launch the Python MCP server without polluting your system Python.
- **Node.js 20+** — runs the setup, patching, and portable launcher scripts.
- **Copilot Squad 2.0+** initialized with Antigravity support (`npx squad init --client antigravity`).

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
3. Adds `.squad/logs/` to `.gitignore` if missing.
4. Patches `.agents/agents/squad.md` (both YAML frontmatter **and** `## Dispatch adapter: Google Antigravity`).
5. Skips global `squad_state` registration by default because ACP attaches `squad_state` inline via `session/new` (pass `--register-mcp` if you also want it registered globally for standalone `agy` sessions).

*(Optional flags: `--sync-members`, `--register-mcp`, `--dry-run`, `--if-agy-present`, `--repo <dir>`.)*

## Usage in Antigravity App (Desktop / IDE)

> Make sure `agy` is installed on `PATH` and authenticated (`agy login --status`). You do **not** need to start `agy acp` separately — `squad-model-router` spawns and cleans up an ephemeral `agy acp --stdio` process per specialist call automatically.

1. Open **Customizations / Plugins** (or click `[squad-model-router](customization://squad-model-router)`) and confirm it is **enabled** with `1 skill`, `1 rule`, `1 hook`, and `1 MCP server`.
   *(If you just installed it, reload the window or restart the app so the UI picks up the MCP server.)*
2. Open **Additional Options (`...`) > MCP Servers** and confirm `router` is connected and exposes `run_squad_agent`, `wait_squad_agent`, and `cancel_squad_agent`.
3. Open a Squad repository that has been bootstrapped (see Quick Start above).
4. Start a conversation with the **Squad** coordinator agent (selecting `squad` in the agent selector).
5. When the coordinator dispatches specialists, you will see:
   - A pre-spawn acknowledgment in chat naming each specialist's pinned model and thinking level (e.g., `Launching Backend (gemini-4-neon / HIGH) to ...`).
   - Live MCP `ctx.info` / progress updates during execution (including `permission allow/deny ...` verdicts).
   - Completed header lines on every returned specialist result: `[squad-model-router | member=backend | backend=acp | model=gemini-4-neon | thinking=HIGH | permission_mode=policy]`.

---

## Usage in Antigravity CLI (`agy`)

### Verify Environment

```bash
agy login --status   # Confirm active Google OAuth / subscription session
agy models           # Confirm available Gemini model slugs & effort tiers
agy plugin list      # Confirm squad-model-router is enabled
agy acp --help       # Confirm ACP server support in your agy CLI
```

### Run Squad

```bash
cd /path/to/your-squad-repo
agy --agent squad
```

*(Parallel specialist calls spawn one isolated short-lived `agy acp --stdio` child process per active specialist and terminate each when its turn completes — zero idle daemons.)*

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
{"timestamp":"...","event":"started","run_id":"a1b2c3d4e5f6","backend":"acp","permission_mode":"policy","permission_denials":0,"stream_log":".squad/logs/runs/a1b2c3d4e5f6-backend.jsonl","member":"backend","model":"gemini-4-neon","thinking":"HIGH","clamped_from":null,"used_fallback":false,"status":"running"}
{"timestamp":"...","event":"completed","run_id":"a1b2c3d4e5f6","backend":"acp","permission_mode":"policy","permission_denials":0,"stream_log":".squad/logs/runs/a1b2c3d4e5f6-backend.jsonl","member":"backend","model":"gemini-4-neon","thinking":"HIGH","clamped_from":null,"used_fallback":false,"status":"ok","duration_ms":14210,"conversation_id":"...","conversation_cleaned":true,"usage":{"inputTokens":1200,"outputTokens":450,"thoughtTokens":180,"totalTokens":1650}}
```

### Live Subagent Streaming (`stream_logs`) & Ephemeral Conversation Cleanup (`cleanup_conversations`)

- **Per-run raw NDJSON stream log (`stream_logs: true`):** `.squad/logs/runs/<run_id>-<member>.jsonl` records all ACP JSON-RPC frames and router `_router_event: "permission"` allow/deny decisions. Tail it live with `tail -f .squad/logs/runs/<run_id>-<member>.jsonl`. Disable with `"stream_logs": false` or `SQUAD_STREAM_LOGS=0`.
- **Live MCP & stderr milestones:** Session metadata, tool state transitions, permission verdicts, and cleanup status emit via FastMCP `ctx.info` and MCP `stderr`.
- **Auto-cleanup of saved specialist conversations (`cleanup_conversations: true`):** Every `agy acp` run persists a saved conversation (~480 KB) on disk. By default, the router runs `agy conversations clean --yes <session_id>` after the specialist exits so ephemeral subagent runs do not clutter `agy conversations list` (your coordinator conversation is untouched). Set `"cleanup_conversations"` to `"on_success"` (keep failed runs for debugging) or `false` / `"never"` to retain all conversations (overridable via `SQUAD_CLEANUP_CONVERSATIONS`).
- **Long-running specialists (`mcp_wait_slice_seconds`, default `120`), `idle_timeout_seconds` (default `180`), `wait_squad_agent`, & `cancel_squad_agent`:** `agy` cancels any single MCP tool call after `180s` by default (see [antigravity-cli#780](https://github.com/google-antigravity/antigravity-cli/issues/780)). As an additional guardrail, `mcp_config.json` also sets `timeoutSeconds: 600`. If a specialist (such as `gemini-4-carbon` at `HIGH` or a cold Maven/Gradle build) is still working at `mcp_wait_slice_seconds` (`SQUAD_MCP_WAIT_SLICE_SECONDS`), `run_squad_agent` keeps the `agy acp` subprocess alive, emits periodic progress heartbeats, and returns `status=running` with a `run_id` so the coordinator calls `wait_squad_agent(run_id)` until completion (up to `timeout_seconds`). If `agy acp` emits no stdout activity for `idle_timeout_seconds` (`0` / `null` / `false` disables; overridable via `SQUAD_IDLE_TIMEOUT_SECONDS`), the watchdog aborts the stalled run automatically. Call `cancel_squad_agent(run_id)` to stop an unneeded or stuck specialist immediately. Timeouts and cancellations send a bounded `2s` `session/cancel`, shield cleanup, and record `"status": "cancelled"` / `"timeout"` in `routing-audit.jsonl`.

## Routing & Team Discovery

`templates/routing.default.json` is team-agnostic — it ships only `default` and Squad's 4 built-in support agents:

| Entry | Model | Thinking | Cap |
|---|---|---|---|
| `scribe` | `gemini-helium` | `LOW` | `XHIGH` |
| `ralph` | `gemini-4-hydrogen` | `MEDIUM` | `XHIGH` |
| `rai` | `gemini-4-carbon` | `HIGH` | `HIGH` |
| `fact-checker` | `gemini-4-carbon` | `HIGH` | `HIGH` |
| `default` | `gemini-4-hydrogen` | `MEDIUM` | `XHIGH` |

When `sync-routing-members.mjs` (or `bootstrap-squad-repo.mjs` / the `PostToolUse` hook) reads `.squad/team.md`, it skips `@copilot` and human rows and appends only missing members using these role defaults (matched top-to-bottom on the `Role` column, so specialized titles like `"Test Engineer"` or `"DevOps Engineer"` match before generic `engineer` / `developer`):

| Role Keywords | Starting Model | Thinking |
|---|---|---|
| `architect`, `lead`, `principal`, `staff`, `security`, `reviewer` | `gemini-4-carbon` | `HIGH` *(max)* |
| `qa`, `test`, `tester`, `testing`, `sdet`, `quality`, `verification` | `gemini-helium` | `MEDIUM` |
| `devops`, `sre`, `site reliability`, `infrastructure`, `infra`, `platform`, `cloud`, `release`, `ci/cd`, `ci`, `ops` | `gemini-4-hydrogen` | `HIGH` |
| `docs`, `documentation`, `writer`, `devrel`, `scribe`, `changelog` | `gemini-helium` | `LOW` |
| `backend`, `frontend`, `full-stack`, `engineer`, `developer`, `mobile`, `api`, `data`, `ml` | `gemini-4-neon` | `HIGH` |
| Anything else | `gemini-4-hydrogen` | `MEDIUM` |

See [`examples/routing/routing.example.json`](./examples/routing/routing.example.json) for a full custom-cast example. Per-call `model_override` / `thinking_override` (`LOW`–`XHIGH`) are supported; `XHIGH` on `gemini-4-carbon` is automatically clamped to `HIGH` and logged (`"clamped_from": "XHIGH"`).

## Permissions, Security & Auth (ACP)

Every specialist runs in `mode: "default"` **without** `--dangerously-skip-permissions`. The router intercepts every `session/request_permission` callback and evaluates it with `policy.py` before replying `allow` or `deny`.

> **Important — When `agy`'s Terminal Sandbox Must Be Disabled:**
> - **Native host (macOS / Linux / Windows outside Docker):** Leave `enableTerminalSandbox` enabled (default). `agy acp --stdio` inherits it automatically, giving you **both** the OS terminal sandbox and the ACP policy gate.
> - **Standard unprivileged Docker Dev Containers (default Docker seccomp, no `SYS_ADMIN`):** `agy`'s nested Linux sandbox **cannot run** — every shell command in both the coordinator and `agy acp` workers fails immediately with `fork/exec /usr/local/bin/agy: operation not permitted`, so the plugin will not work for shell tasks unless you either:
>   1. **Disable `agy`'s inner sandbox** (`enableTerminalSandbox: false`, `acp_sandbox: false` — Option 1 in `examples/devcontainer/devcontainer.json`), accepting that `policy.py` is application-layer filtering only (allowed interpreters/build tools like `node`, `python3`, `mvn`, or `npm` can still read container env vars or reach the network unless paired with container-level egress firewalling or strict `allowed_command_prefixes`), **or**
>   2. **Relax Docker's container boundary** (`SYS_ADMIN`, `seccomp=unconfined`, `apparmor=unconfined`, `SQUAD_ACP_SANDBOX=1` — Option 2 in `examples/devcontainer/devcontainer.sandbox-enabled.json`) so `agy`'s nested Linux sandbox can execute.

### Policy Configuration (`.squad/routing.json`)

Configure top-level `"permissions"` and optionally override any field per member under `members.<name>.permissions`:

| Key | Default | Purpose |
|---|---|---|
| `mode` | `"policy"` | `"policy"` (enforced rules below), `"read_only"` (blocks writes & shell), or `"allow_all"` (still blocks nested recursion). |
| `allow_bypass_sandbox` | `false` | Denies `run_command` calls requesting `BypassSandbox: true`. |
| `allow_shell` | `true` | Toggle shell command execution. |
| `allow_writes` | `true` | Toggle file edits/writes/deletes. |
| `allow_outside_workspace_writes` | `false` | Restricts writes to `workspace_dir` / `repo_root`. |
| `protected_path_patterns` | `.squad/casting/**`, `**/.env*`, `**/.ssh/**`, `**/.gemini/**`, `**/.git-credentials`, `**/.aws/**`, `**/.kube/**` | Blocks reads and writes matching these globs. |
| `denied_command_patterns` | Regexes blocking `curl`, `wget`, `nc`/`ncat`, `Invoke-WebRequest`/`irm`, `printenv`/`env`, `.env`, `.ssh`, `.gemini`, `.git-credentials` | Case-insensitive regex denylist for shell commands. |
| `allowed_command_prefixes` | `[]` (no allowlist) | Optional strict prefix allowlist checked against every `;`, `&&`, `||`, `\|` command segment. |
| `allowed_write_paths` | `[]` (all workspace paths) | Optional glob allowlist restricting where a member can write (e.g., `["src/test/**"]` for QA). |

- **Nested recursion** (`run_squad_agent`, `invoke_subagent`, or any `squad_*_router` MCP tool) is **always denied**, even in `"allow_all"` mode.
- **Unknown tools** fail closed (denied).
- **Optional OS sandbox flag:** Set `"acp_sandbox": true` in `.squad/routing.json` (or `SQUAD_ACP_SANDBOX=1`) to pass `--sandbox` to `agy acp`.
- **Legacy backend notice:** `"backend": "cli"` and `"backend": "sdk"` have been replaced by `"backend": "acp"`. Remove `"backend"` or set `"backend": "acp"` in older `.squad/routing.json` files.

### Supported Auth Modes

`agy acp` natively supports all three Antigravity auth modes with zero extra packages:
- **Google AI Subscription** (`oauth-personal`) — default after `agy login`.
- **Gemini Developer API** (`gemini-api-key`) — via `GEMINI_API_KEY`.
- **Vertex AI / Enterprise** (`agent-platform`) — via Application Default Credentials.

## How It Works & Repo Changes

```mermaid
sequenceDiagram
    participant Coord as Coordinator (agy --agent squad)
    participant Router as squad-model-router (MCP Server + ACP Client)
    participant Logs as .squad/logs/
    participant Worker as Specialist (agy acp --stdio)
    participant State as squad_state (MCP)

    Coord->>Coord: Announce pinned model & thinking level
    Coord->>Router: MCP: run_squad_agent(member, task, workspace_dir, decisions)
    Router->>Router: Resolve routing.json + Carbon cap + policy
    Router->>Logs: Append "started" event (routing-audit.jsonl)
    Router->>Worker: Spawn ephemeral agy acp --stdio (SQUAD_SUBAGENT_ACTIVE=1)
    Router->>Worker: ACP: initialize + session/new (inline mcpServers)
    Router->>Worker: ACP: set model, thought_level, mode="default"
    Router->>Worker: ACP: session/prompt (charter + decisions + task)

    Worker-->>Router: ACP: session/update (chunks, tool states — resets idle watchdog)
    Router-->>Logs: Append raw frames (runs/<run_id>-<member>.jsonl)
    Router-->>Coord: MCP: progress heartbeat (every 15s)
    Worker->>Router: ACP: session/request_permission (toolCall)
    Router->>Router: Policy gate evaluates command / path / MCP
    Router-->>Worker: allow / deny (+ log _router_event="permission")
    Worker->>State: MCP: squad_state_* / squad_decide (inline attached)

    opt Runs past mcp_wait_slice_seconds (120s)
        Router-->>Coord: status=running (run_id + recent activity, worker stays alive)
        Coord->>Router: MCP: wait_squad_agent(run_id) — or cancel_squad_agent(run_id)
    end

    alt Normal completion
        Worker-->>Router: ACP: prompt result + usage
    else idle_timeout_seconds (180s), timeout_seconds (600s), or cancel
        Router->>Worker: ACP: session/cancel (2s bound) + terminate
    end

    Router->>Router: Shielded cleanup (agy conversations clean)
    Router->>Logs: Append "completed" event (ok / timeout / cancelled)
    Router-->>Coord: Routing header + specialist response (or error/cancel status)
```

### Required & Recommended Modifications to Copilot Squad Repositories

| File | Required? | Managed By | What Changes |
|---|---|---|---|
| `.squad/routing.json` | **Required** | `bootstrap-squad-repo.mjs` (or copy from `templates/routing.default.json`) | Defines `"backend": "acp"`, `stream_logs`, `acp_sandbox`, `cleanup_conversations`, `timeout_seconds`, `mcp_wait_slice_seconds`, `idle_timeout_seconds`, `model_caps`, `permissions`, `default`, and per-member pinned model + thinking level. |
| `.agents/agents/squad.md` | **Required** | `scripts/patch-squad-adapter.mjs` (auto-reapplied by `PostToolUse` hook after `squad upgrade` / `squad client sync`) | Patches **YAML frontmatter** (adds `inheritMcp: true`, `inheritCustomizations: true`, strips `invoke_subagent` and `call_mcp_tool` from `tools:`, and removes any legacy duplicate `squad_model_router` entry so a single router server is inherited from `mcp_config.json`) and replaces **`## Dispatch adapter: Google Antigravity`**. |
| Global `squad_state` MCP | Optional | `scripts/register-squad-mcp.mjs` (`--register-mcp`) | ACP workers attach `squad_state` inline via `session/new` automatically; global registration is only needed for standalone `agy` sessions. |
| `.gitignore` | **Recommended** | `bootstrap-squad-repo.mjs` | Adds `.squad/logs/`. |
| `.squad/agents/<member>/charter.md` | Optional | Manual (see `templates/charter-model-section.md`) | Updates `## Model` notes to reference `.squad/routing.json` so humans and agents see a single source of truth. |
| `.squad/casting/*` | **Do NOT edit** | Squad CLI | Checksummed pair (`registry.json`, `history.json`, `registry-history.commit.json`); manual edits break `squad upgrade`. |

- **MCP discovery & inline worker attachment:** Before `session/new`, `mcp_discovery.py` discovers non-router MCP servers in precedence order (first definition wins): `.agents/agents/squad.md` frontmatter → `.agents/mcp_config.json` → `.mcp.json` → `.agents/plugins/*/mcp_config.json` (with `${PLUGIN_ROOT}` expanded). All `squad_*_router` variants are excluded and denied to prevent recursion. Discovered MCP servers (including `squad_state`) attach inline to each `agy acp` worker and are auto-allowed by the permission policy (even in `"read_only"` mode). Because workers run with `--include-default-customizations=false`, global Antigravity plugins/MCPs are not automatically inherited — declare any extra MCP server you want specialists to use in `.agents/mcp_config.json`, `.mcp.json`, or `.agents/agents/squad.md`.
- **State backends / `StorageProvider`:** On non-local `stateBackend` values (`orphan`, `two-layer`, `sqlite`, custom), specialists are directed to call `squad_state_read("decisions.md")` instead of reading `.squad/decisions.md` from disk.
- **Linked teams (`teamRoot`):** Static `team.md` / `charter.md` files resolve from `teamRoot`, while `.squad/routing.json` and `.squad/logs/` stay project-local.

### Upgrade & Lifecycle Persistence

This plugin's `hooks.json` registers a `PostToolUse` hook matching `run_command`. It automatically handles all Squad lifecycle stages (so there is no chicken-and-egg problem on blank-slate repos):

1. **Blank-slate container boot:** `postCreateCommand` skips repo bootstrapping cleanly if `.agents/agents/squad.md` does not exist yet.
2. **`squad init`:** Creates universal `.squad/routing.json` (`default` + built-ins + ACP `permissions`) and patches `.agents/agents/squad.md`.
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
    Hook1 --> Defaults["Create universal routing.json (default + 4 built-ins + permissions) & patch squad.md"]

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

## Dev Containers

Templates live in [`examples/devcontainer/`](./examples/devcontainer/):
- `devcontainer.json` — **Option 1 (default):** sets `enableTerminalSandbox: false` in `~/.gemini/antigravity-cli/settings.json` while keeping Docker's default seccomp boundary. The ACP permission policy gate remains active.
- `devcontainer.sandbox-enabled.json` — **Option 2:** grants `SYS_ADMIN` / relaxed seccomp so `agy`'s nested sandbox runs inside Docker, and sets `SQUAD_ACP_SANDBOX=1` out of the box.
- For untrusted repos or dependencies, pair either option with **container-level egress firewalling** (a Squid domain-allowlist proxy sidecar attached to an `internal: true` Docker network) so even approved commands like `mvn test` or `npm test` cannot reach arbitrary external hosts.

See [`examples/devcontainer/README.md`](./examples/devcontainer/README.md) for details.

## Uninstall & Revert

> **Order matters:** Uninstall the plugin **before** restoring `.agents/agents/squad.md` (or running `squad upgrade` / `squad client sync`), otherwise the `PostToolUse` hook re-patches `squad.md`.

```bash
# macOS / Linux / Dev Container
node ~/.gemini/config/plugins/squad-model-router/scripts/uninstall-squad-repo.mjs --uninstall-plugin
```

```powershell
# Windows PowerShell
node "$env:USERPROFILE\.gemini\config\plugins\squad-model-router\scripts\uninstall-squad-repo.mjs" --uninstall-plugin
```

Flags: `--dry-run`, `--uninstall-plugin`, `--keep-routing`, `--keep-logs`, `--keep-gitignore`, `--remove-mcp` (removes global `squad_state` if added), `--if-agy-present`, `--repo <dir>`.

Manual fallback:
1. `agy plugin uninstall squad-model-router` (or delete `.agents/plugins/squad-model-router/`).
2. `npx squad upgrade --client antigravity` (or `git checkout -- .agents/agents/squad.md`).
3. Delete `.squad/routing.json`, `.squad/logs/`, `.squad/.scratch/`, and the router lines in `.gitignore` (optionally run `agy mcp remove squad_state`).

## Development & Troubleshooting

See [`CONTRIBUTING.md`](./CONTRIBUTING.md) for repository layout and design invariants.

### Verification

```bash
uv run --directory router --extra dev pytest -v
node --check scripts/patch-squad-adapter.mjs
node --check scripts/sync-routing-members.mjs
node --check scripts/register-squad-mcp.mjs
node --check scripts/configure-agy-settings.mjs
node --check scripts/install-router-plugin.mjs
node --check scripts/bootstrap-squad-repo.mjs
node --check scripts/uninstall-squad-repo.mjs
node --check scripts/bump-version.mjs
agy plugin validate --strict .
```

### Troubleshooting

| Error | Cause | Fix |
|---|---|---|
| `Backend 'cli' / 'sdk' is no longer supported` | Legacy `.squad/routing.json`. | Remove `"backend"` or set `"backend": "acp"` and add optional `"permissions"`. |
| `fork/exec /usr/local/bin/agy: operation not permitted` | Docker seccomp blocks `agy`'s nested sandbox. | Run `scripts/configure-agy-settings.mjs` (Option 1) or use `devcontainer.sandbox-enabled.json` (Option 2). |
| `tool run_squad_agent is not enabled for server ...` | Missing `inheritMcp: true` in `squad.md` or disabled/uninstalled `squad-model-router` plugin. | Check `agy plugin list`, run `scripts/patch-squad-adapter.mjs`, and restart `agy --agent squad`. |
| `unknown component: tool "call_mcp_tool" not found in registry` | `call_mcp_tool` manually listed in `squad.md` `tools:`. | Re-run `scripts/patch-squad-adapter.mjs`. |
| Specialist command or edit was denied (`denials > 0`) | Blocked by ACP `permissions` policy. | Inspect `_router_event: "permission"` in `.squad/logs/runs/<run_id>-<member>.jsonl` and adjust `.squad/routing.json` if intentional. |
| `status=running` returned before specialist finishes | Specialist exceeded `mcp_wait_slice_seconds` (default `120s`, below `agy`'s `180s` MCP ceiling). | Expected behavior for long runs (e.g. Carbon `HIGH` or cold builds) — the coordinator calls `wait_squad_agent(run_id)` to keep waiting up to `timeout_seconds`, or `cancel_squad_agent(run_id)` to abort. |
| `agy acp produced no output for ... (idle timeout)` | Specialist subprocess stalled with no stdout JSON-RPC frames for `idle_timeout_seconds` (default `180s`). | Inspect `.squad/logs/runs/<run_id>-<member>.jsonl`; raise `idle_timeout_seconds` (or set `0` to disable) for silent long builds, or re-run with a narrower task. |
| `Nested subagent dispatch blocked (SQUAD_SUBAGENT_ACTIVE=1)` | Specialist tried to delegate recursively. | Expected behavior — specialists complete work directly. |
