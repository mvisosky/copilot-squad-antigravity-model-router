#!/usr/bin/env node
/**
 * One-command bootstrapper to enable `squad-model-router` in any
 * Copilot Squad repository on Google Antigravity.
 *
 * Steps performed:
 *   1. Verifies `.squad/` and `.agents/agents/squad.md` exist.
 *   2. Creates `.squad/routing.json` from `templates/routing.default.json` (if absent)
 *      and/or appends any newly cast members from `.squad/team.md` without
 *      overwriting existing entries.
 *   3. Ensures `.squad/logs/` is in `.gitignore`.
 *   4. Runs `patch-squad-adapter.mjs --repo <repo>`.
 *   5. Optionally (only with `--register-mcp`) runs `register-squad-mcp.mjs --repo <repo>`.
 *      Under the unified ACP backend (`agy acp`), `squad_state` is attached inline via
 *      `session/new` `mcpServers`, so global registration is optional.
 *
 * Flags:
 *   --repo <dir>      Explicit repository root override (default: cwd).
 *   --sync-members    Explicitly emphasize syncing newly cast members from `.squad/team.md`
 *                     (always performed idempotently by default).
 *   --register-mcp    Also register `squad_state` globally via `agy mcp add`.
 *   --skip-mcp        Accepted for backwards compatibility (default is now to skip).
 *   --if-agy-present  Pass `--if-agy-present` to `register-squad-mcp.mjs`.
 *   --dry-run         Preview actions without writing files.
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { syncRoutingFromTeam } from "./sync-routing-members.mjs";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const PATCH_SCRIPT = path.join(SCRIPT_DIR, "patch-squad-adapter.mjs");
const REGISTER_MCP_SCRIPT = path.join(SCRIPT_DIR, "register-squad-mcp.mjs");

function parseArgs(argv) {
  const opts = {
    repo: null,
    syncMembers: false,
    registerMcp: false,
    ifAgyPresent: false,
    dryRun: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--register-mcp") {
      opts.registerMcp = true;
    } else if (arg === "--skip-mcp") {
      opts.registerMcp = false;
    } else if (arg === "--sync-members") {
      opts.syncMembers = true;
    } else if (arg === "--if-agy-present") {
      opts.ifAgyPresent = true;
    } else if (arg === "--dry-run") {
      opts.dryRun = true;
    } else if (arg === "--repo" && i + 1 < argv.length) {
      opts.repo = argv[i + 1];
      i += 1;
    } else if (arg.startsWith("--repo=")) {
      opts.repo = arg.slice("--repo=".length);
    }
  }
  return opts;
}

function ensureGitignoreEntries(repoRoot, entries, dryRun) {
  const gitignorePath = path.join(repoRoot, ".gitignore");
  const existing = fs.existsSync(gitignorePath)
    ? fs.readFileSync(gitignorePath, "utf8")
    : "";
  const lines = new Set(existing.split(/\r?\n/).map((line) => line.trim()));
  const missing = entries.filter((entry) => !lines.has(entry));

  if (missing.length === 0) {
    process.stdout.write(
      `bootstrap-squad-repo: .gitignore already contains ${entries.join(", ")}.\n`
    );
    return;
  }

  if (dryRun) {
    process.stdout.write(
      `bootstrap-squad-repo: [dry-run] would append to .gitignore: ${missing.join(", ")}\n`
    );
    return;
  }

  const eol = existing.includes("\r\n") ? "\r\n" : "\n";
  const prefix =
    existing.length === 0 || existing.endsWith("\n") ? "" : eol;
  const block = `${prefix}# Squad model router runtime artifacts${eol}${missing.join(eol)}${eol}`;
  fs.appendFileSync(gitignorePath, block, "utf8");
  process.stdout.write(
    `bootstrap-squad-repo: added ${missing.join(", ")} to .gitignore.\n`
  );
}

function runNodeScript(scriptPath, args) {
  const res = spawnSync(process.execPath, [scriptPath, ...args], {
    encoding: "utf8",
    stdio: "inherit",
  });
  if (res.error) {
    process.stderr.write(
      `bootstrap-squad-repo: failed to execute ${scriptPath}: ${res.error.message}\n`
    );
    process.exit(1);
  }
  if ((res.status ?? 0) !== 0) {
    process.exit(res.status ?? 1);
  }
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const repoRoot = opts.repo ? path.resolve(opts.repo) : process.cwd();
  const squadDir = path.join(repoRoot, ".squad");
  const squadMdPath = path.join(repoRoot, ".agents", "agents", "squad.md");

  if (!fs.existsSync(squadDir) || !fs.existsSync(squadMdPath)) {
    process.stderr.write(
      `bootstrap-squad-repo: Copilot Squad is not initialized for Antigravity in ${repoRoot}.\n` +
        "Run `npx squad init --client antigravity` first and re-run this script.\n"
    );
    process.exit(1);
  }

  // 1. Create routing.json (if absent) and sync any newly cast members from team.md
  const syncResult = syncRoutingFromTeam(repoRoot, { dryRun: opts.dryRun });
  const dryPrefix = opts.dryRun ? "[dry-run] " : "";
  if (syncResult.status === "created") {
    process.stdout.write(
      `bootstrap-squad-repo: ${dryPrefix}created ${syncResult.path}` +
        (syncResult.added.length > 0
          ? ` (added: ${syncResult.added.map((m) => `${m.slug}=${m.model}/${m.thinking}`).join(", ")})`
          : " from templates/routing.default.json") +
        ".\n"
    );
  } else if (syncResult.status === "updated") {
    process.stdout.write(
      `bootstrap-squad-repo: ${dryPrefix}synced ${syncResult.path} ` +
        `(added: ${syncResult.added.map((m) => `${m.slug}=${m.model}/${m.thinking}`).join(", ")}).\n`
    );
  } else if (syncResult.status === "up_to_date") {
    process.stdout.write(
      `bootstrap-squad-repo: keeping existing ${syncResult.path} (no new members in team.md).\n`
    );
  }

  // 2. Ensure .gitignore includes runtime logs
  ensureGitignoreEntries(repoRoot, [".squad/logs/"], opts.dryRun);

  // 3. Patch .agents/agents/squad.md
  if (opts.dryRun) {
    process.stdout.write(
      `bootstrap-squad-repo: [dry-run] would run patch-squad-adapter.mjs --repo ${repoRoot}\n`
    );
  } else {
    runNodeScript(PATCH_SCRIPT, ["--repo", repoRoot]);
  }

  // 4. Optional global squad_state registration (ACP attaches it inline by default)
  if (opts.registerMcp) {
    const mcpArgs = ["--repo", repoRoot];
    if (opts.ifAgyPresent) {
      mcpArgs.push("--if-agy-present");
    }
    if (opts.dryRun) {
      mcpArgs.push("--dry-run");
    }
    runNodeScript(REGISTER_MCP_SCRIPT, mcpArgs);
  } else {
    process.stdout.write(
      "bootstrap-squad-repo: skipping global squad_state registration (ACP attaches squad_state inline via session/new; pass --register-mcp if needed globally).\n"
    );
  }

  process.stdout.write("bootstrap-squad-repo: done.\n");
}

main();
