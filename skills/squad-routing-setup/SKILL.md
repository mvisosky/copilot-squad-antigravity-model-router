---
name: squad-routing-setup
description: Bootstraps and verifies squad-model-router for any Copilot Squad repository on Google Antigravity, including universal .squad/routing.json, automatic .squad/team.md member discovery, global squad_state MCP registration, and patching .agents/agents/squad.md.
---

# Squad Routing Setup

Use this skill when setting up `squad-model-router` in a new, blank-slate, or upgraded Copilot Squad repository on **Google Antigravity App (Desktop / IDE)** or **Google Antigravity CLI (`agy`)**.

> **Note:** Both App and CLI share this plugin, rules, skills, hooks, and MCP config. The top-level `"backend"` field in `.squad/routing.json` (`"cli"` default vs. `"sdk"`) is an explicit switch with **no silent fallback** between them. Even when running sessions in Antigravity App, `"backend": "cli"` dispatches specialists via headless `agy --print` and requires `agy` on `PATH` (or switch to `"backend": "sdk"`, which uses `GEMINI_API_KEY` unless `GOOGLE_GENAI_USE_VERTEXAI=1` or unset → Vertex AI ADC).

## Quick Setup (Recommended)

Run the all-in-one bootstrap script from the target Squad repository root:

```bash
node <plugin-dir>/scripts/bootstrap-squad-repo.mjs
```

It automatically:
1. Creates `.squad/routing.json` from the universal template (`default` + built-ins `scribe`, `ralph`, `rai`, `fact-checker`).
2. Reads `.squad/team.md`'s `## Members` table and adds role-based starting routes for every cast member (skipping `@copilot` and human rows) without overwriting existing entries.
3. Adds `.squad/logs/` and `.squad/.scratch/` to `.gitignore` if missing.
4. Patches `.agents/agents/squad.md` (frontmatter + dispatch adapter).
5. Registers `squad_state` globally via `agy mcp add`.

*(Pass `--sync-members` after casting new members manually, `--if-agy-present` inside Dev Container `postCreateCommand` scripts, `--skip-mcp` to skip global `squad_state` registration, or `--dry-run` to preview.)*

## Lifecycle Automation (Zero Chicken-and-Egg)

The plugin's `PostToolUse` hook automatically runs on `squad init`, `squad cast`, `squad client sync`, and `squad upgrade`:
- **`squad init`** → creates universal `.squad/routing.json` and patches `.agents/agents/squad.md`.
- **`squad cast` / `squad client sync`** → appends newly cast members from `.squad/team.md` with role-based defaults without overwriting customizations.
- **`squad upgrade`** → re-applies the `.agents/agents/squad.md` frontmatter and dispatch adapter patch.

If a member is ever invoked before syncing, `squad-model-router` gracefully falls back to `"default"` (`gemini-4-hydrogen` / `MEDIUM`).

## Manual Step-by-Step Setup

1. **Ensure Squad is initialized:**
   For a blank slate, run:
   ```bash
   npx squad init --client antigravity
   ```

2. **Create or sync `.squad/routing.json`:**
   ```bash
   node <plugin-dir>/scripts/sync-routing-members.mjs
   ```
   See `<plugin-dir>/examples/routing/routing.example.json` for a complete custom-cast example.

3. **Register `squad_state` globally for headless `agy --print` workers:**
   ```bash
   node <plugin-dir>/scripts/register-squad-mcp.mjs
   ```

4. **Patch `.agents/agents/squad.md` (frontmatter + dispatch adapter):**
   ```bash
   node <plugin-dir>/scripts/patch-squad-adapter.mjs
   node <plugin-dir>/scripts/patch-squad-adapter.mjs --check
   ```

5. *(Optional)* **Update specialist charters:**
   Replace model notes in `.squad/agents/<member>/charter.md` using `templates/charter-model-section.md` so charters point to `.squad/routing.json`. Never edit `.squad/casting/*`.

6. **Verify auth, model slugs, plugin, and MCP registration:**
   ```bash
   agy login --status
   agy models
   agy plugin list
   agy mcp list
   ```

## Uninstall & Revert

Uninstall or disable `squad-model-router` **before** reverting `.agents/agents/squad.md` (or running `squad upgrade` / `squad client sync`) so the `PostToolUse` hook does not re-patch `squad.md`:

```bash
node <plugin-dir>/scripts/uninstall-squad-repo.mjs --uninstall-plugin
```

Common flags: `--dry-run` (preview only), `--keep-routing` (preserve `.squad/routing.json`), `--keep-logs` (preserve `.squad/logs/` and `.squad/.scratch/`), `--keep-gitignore`, `--remove-mcp` (also run `agy mcp remove squad_state`), `--if-agy-present`, and `--repo <dir>`.
