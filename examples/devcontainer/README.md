# Dev Container Samples

Two ready-to-use Dev Container templates for running Copilot Squad + Google Antigravity (`agy acp`) with `squad-model-router`:

- [`devcontainer.json`](./devcontainer.json) — **Option 1 (Default docker boundary):** Disables `agy`'s nested Linux terminal sandbox inside Docker (`enableTerminalSandbox: false`, `acp_sandbox: false`) so both the coordinator and ACP workers can execute shell commands while keeping Docker's default seccomp/capability boundary intact. Pair with the ACP permission policy gate in `.squad/routing.json` and, for untrusted repos or dependencies, container-level egress firewalling.
- [`devcontainer.sandbox-enabled.json`](./devcontainer.sandbox-enabled.json) — **Option 2 (Nested sandbox enabled):** Grants `SYS_ADMIN` and relaxes seccomp/AppArmor so `agy`'s inner Linux sandbox can run inside the container. Keeps `enableTerminalSandbox` enabled and sets `"remoteEnv": { "SQUAD_ACP_SANDBOX": "1" }` so spawned `agy acp` workers explicitly pass `--sandbox` out of the box (even if `settings.json` is later changed).

Both use:
- `ghcr.io/mvisosky/devcontainer-features/antigravity-cli:1`
- `ghcr.io/mvisosky/devcontainer-features/squad-cli:2`
- `ghcr.io/mvisosky/devcontainer-features/uv:0`

## Why Option 1 or Option 2 Is Needed

When `agy` runs a shell command on Linux, it re-execs `/usr/local/bin/agy` as a sandbox helper using Linux user namespaces / seccomp. Under Docker's default security profile, that fails immediately with:

```text
Command failed to run: fork/exec /usr/local/bin/agy: operation not permitted.
```

In a standard unprivileged Docker container, shell commands will fail in **both** the coordinator and `agy acp` workers — rendering the router unusable for shell tasks — unless you choose **Option 1** (disable `agy`'s inner OS sandbox) or **Option 2** (grant `SYS_ADMIN` and unconfined seccomp/AppArmor).

Verified directly inside an unprivileged Dev Container (`agy acp --stdio`):
- `agy acp --stdio` inherits `enableTerminalSandbox` from `~/.gemini/antigravity-cli/settings.json` (default `true`), so shell commands fail even without `--sandbox` unless `enableTerminalSandbox` is `false`.
- Passing `--sandbox` (`acp_sandbox: true` or `SQUAD_ACP_SANDBOX=1`) overrides `enableTerminalSandbox: false` and re-enables the nested sandbox.
- The ACP `session/request_permission` policy gate runs independently of the OS sandbox and still blocks denied commands (e.g. `curl`) when `enableTerminalSandbox` is `false`.

## Security Trade-Offs & Defense in Depth

Under the unified **ACP (`agy acp`)** backend, `squad-model-router` no longer uses `--dangerously-skip-permissions`. Every specialist tool call passes through `session/request_permission`, enforcing `.squad/routing.json`'s `permissions` policy (`protected_path_patterns`, `denied_command_patterns`, `allow_bypass_sandbox: false`, workspace-only writes, optional `read_only`, `allowed_command_prefixes`, `allowed_write_paths`).

> **Note:** `policy.py` is **application-layer filtering**, not an OS-level sandbox. Under **Option 1** (`enableTerminalSandbox: false`), any allowed interpreter or build tool (`node`, `python3`, `mvn`, `npm`) can still read container environment variables or make outbound HTTP requests unless constrained by container-level egress firewalling (a Squid allowlist proxy on an `internal: true` Docker network) or strict `allowed_command_prefixes`.

| Layer | Option 1 (`devcontainer.json`) | Option 2 (`devcontainer.sandbox-enabled.json` + `"acp_sandbox": true`) |
|---|---|---|
| **Container → Host boundary** | Stronger (default Docker seccomp & no `SYS_ADMIN`) | Relaxed (`SYS_ADMIN`, `seccomp=unconfined`, `apparmor=unconfined`) |
| **ACP Policy Gate** | Active (`session/request_permission`) | Active (`session/request_permission`) |
| **Inner OS Terminal Sandbox** | Disabled (`enableTerminalSandbox: false`, `acp_sandbox: false`) | Enabled (`enableTerminalSandbox` default + `SQUAD_ACP_SANDBOX=1` / `--sandbox`) |

> **Important:** Do not pass sensitive Windows host secrets into the container unless required. For untrusted repositories or dependencies, add **container-level egress firewalling** (a Squid allowlist proxy sidecar attached to an `internal: true` Docker network) so even approved commands like `mvn test` or `npm test` cannot reach arbitrary external hosts.

## Blank-Slate vs. Existing Squad Repo

There is no chicken-and-egg issue when starting a Dev Container on a repo before Squad has been initialized:

1. **Container boot (before Squad is initialized):** `postCreateCommand` checks `if [ -f ".agents/agents/squad.md" ]`, so it skips `bootstrap-squad-repo.mjs` cleanly while still installing the plugin and configuring `agy` settings.
2. **When you run `squad init` / `squad cast`:** The plugin's `PostToolUse` hook automatically creates `.squad/routing.json` (with universal defaults + built-ins + ACP `permissions`), patches `.agents/agents/squad.md`, and appends newly cast members from `.squad/team.md` using role-based starting routes.
3. **If you run `squad init` / `squad cast` manually in a terminal:** Run `bootstrap-squad-repo.mjs` (or `sync-routing-members.mjs`) afterward to catch up idempotently.

## Using Local Plugin Scripts Instead of GitHub URL

If you vendored or cloned this plugin into `.agents/plugins/squad-model-router` inside your repo, you can point `postCreateCommand` at the bundled scripts directly:

```json
"postCreateCommand": {
  "agy-settings": "node .agents/plugins/squad-model-router/scripts/configure-agy-settings.mjs",
  "router-plugin": "node .agents/plugins/squad-model-router/scripts/install-router-plugin.mjs --if-agy-present",
  "squad-bootstrap": "node .agents/plugins/squad-model-router/scripts/bootstrap-squad-repo.mjs"
}
```

## Refreshing the Plugin Inside a Running Container

```bash
agy plugin uninstall squad-model-router
agy plugin install https://github.com/mvisosky/copilot-squad-antigravity-model-router
```

Or using the helper script:

```bash
node ~/.gemini/config/plugins/squad-model-router/scripts/install-router-plugin.mjs --force
```

*(When run from the global `~/.gemini/config/plugins/` install directory, `install-router-plugin.mjs` automatically defaults `--source` to GitHub instead of the deleted install path. Pass `--source <path|url>` to override.)*
