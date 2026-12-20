#!/usr/bin/env node
/**
 * Optional utility to register the repository's `squad_state` MCP server
 * globally via `agy mcp add`.
 *
 * Under the unified ACP backend (`agy acp`), `squad-model-router` already
 * attaches `squad_state` inline via `session/new` `mcpServers`, so running
 * this script is only needed if you want `squad_state` registered globally
 * for standalone `agy` sessions.
 *
 * Flags:
 *   --if-agy-present  Exit 0 cleanly when `agy` is not on PATH.
 *   --dry-run         Print the resolved command without executing it.
 *   --force           Register even if `squad_state` already appears in `agy mcp list`.
 *   --repo <dir>      Explicit repository root override.
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

function parseArgs(argv) {
  const opts = {
    ifAgyPresent: false,
    dryRun: false,
    force: false,
    repo: null,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--if-agy-present") {
      opts.ifAgyPresent = true;
    } else if (arg === "--dry-run") {
      opts.dryRun = true;
    } else if (arg === "--force") {
      opts.force = true;
    } else if (arg === "--repo" && i + 1 < argv.length) {
      opts.repo = argv[i + 1];
      i += 1;
    } else if (arg.startsWith("--repo=")) {
      opts.repo = arg.slice("--repo=".length);
    }
  }
  return opts;
}

function findRepoRoot(startDir) {
  let current = path.resolve(startDir);
  while (true) {
    if (
      fs.existsSync(path.join(current, ".agents", "agents", "squad.md")) ||
      fs.existsSync(path.join(current, ".mcp.json")) ||
      fs.existsSync(path.join(current, ".squad")) ||
      fs.existsSync(path.join(current, ".git"))
    ) {
      return current;
    }
    const parent = path.dirname(current);
    if (parent === current) {
      return path.resolve(startDir);
    }
    current = parent;
  }
}

function parseScalar(raw) {
  const trimmed = raw.trim();
  if (
    (trimmed.startsWith('"') && trimmed.endsWith('"')) ||
    (trimmed.startsWith("'") && trimmed.endsWith("'"))
  ) {
    try {
      return JSON.parse(trimmed);
    } catch {
      return trimmed.slice(1, -1);
    }
  }
  return trimmed;
}

function parseSquadMdFrontmatter(squadMdPath) {
  if (!fs.existsSync(squadMdPath)) {
    return null;
  }
  const content = fs.readFileSync(squadMdPath, "utf8");
  const match = content.match(/^---\r?\n([\s\S]*?)\r?\n---/);
  if (!match) {
    return null;
  }
  const lines = match[1].split(/\r?\n/);
  let inSquadState = false;
  let command = null;
  let args = null;

  for (const line of lines) {
    const nameMatch = line.match(/^\s*-\s*name:\s*["']?([^"'\s]+)["']?\s*$/);
    if (nameMatch) {
      inSquadState = nameMatch[1] === "squad_state";
      continue;
    }
    if (!inSquadState) {
      continue;
    }
    const cmdMatch = line.match(/^\s*command:\s*(.+?)\s*$/);
    if (cmdMatch) {
      command = parseScalar(cmdMatch[1]);
      continue;
    }
    const argsMatch = line.match(/^\s*args:\s*(\[.*\])\s*$/);
    if (argsMatch) {
      try {
        args = JSON.parse(argsMatch[1]);
      } catch {
        // Fall through to .mcp.json fallback.
      }
      continue;
    }
    if (/^\S/.test(line)) {
      break;
    }
  }

  if (command && Array.isArray(args)) {
    return { name: "squad_state", command, args };
  }
  return null;
}

function parseMcpJson(mcpJsonPath) {
  if (!fs.existsSync(mcpJsonPath)) {
    return null;
  }
  try {
    const data = JSON.parse(fs.readFileSync(mcpJsonPath, "utf8"));
    const spec = data?.mcpServers?.squad_state;
    if (spec && typeof spec.command === "string" && Array.isArray(spec.args)) {
      return { name: "squad_state", command: spec.command, args: spec.args };
    }
  } catch {
    return null;
  }
  return null;
}

function getSquadStateSpec(repoRoot) {
  const fromFrontmatter = parseSquadMdFrontmatter(
    path.join(repoRoot, ".agents", "agents", "squad.md")
  );
  if (fromFrontmatter) {
    return { ...fromFrontmatter, source: ".agents/agents/squad.md" };
  }
  const fromMcpJson = parseMcpJson(path.join(repoRoot, ".mcp.json"));
  if (fromMcpJson) {
    return { ...fromMcpJson, source: ".mcp.json" };
  }
  return null;
}

function isAgyAvailable() {
  const res = spawnSync("agy", ["--version"], {
    encoding: "utf8",
    stdio: "pipe",
  });
  return !res.error && res.status === 0;
}

function isSquadStateRegistered() {
  const res = spawnSync("agy", ["mcp", "list"], {
    encoding: "utf8",
    stdio: "pipe",
  });
  if (res.error || res.status !== 0) {
    return false;
  }
  const output = `${res.stdout ?? ""}\n${res.stderr ?? ""}`;
  return /\bsquad_state\b/.test(output);
}

function formatArgForDisplay(arg) {
  if (/[\s"'$`\\]/.test(arg)) {
    return JSON.stringify(arg);
  }
  return arg;
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const repoRoot = opts.repo ? path.resolve(opts.repo) : findRepoRoot(process.cwd());
  const spec = getSquadStateSpec(repoRoot);

  if (!spec) {
    process.stderr.write(
      `squad-model-router: could not locate squad_state launch spec in ${repoRoot}.\n`
    );
    process.exit(1);
  }

  const agyArgs = ["mcp", "add", spec.name, "--", spec.command, ...spec.args];

  if (opts.dryRun) {
    const rendered = ["agy", ...agyArgs].map(formatArgForDisplay).join(" ");
    process.stdout.write(`# Source: ${spec.source}\n${rendered}\n`);
    process.exit(0);
  }

  if (!isAgyAvailable()) {
    if (opts.ifAgyPresent) {
      process.stdout.write(
        "squad-model-router: agy CLI not found on PATH; skipping global squad_state registration.\n"
      );
      process.exit(0);
    }
    process.stderr.write(
      "squad-model-router: agy CLI not found on PATH. Install Antigravity CLI and re-run.\n"
    );
    process.exit(1);
  }

  if (!opts.force && isSquadStateRegistered()) {
    process.stdout.write(
      "squad-model-router: squad_state is already registered in agy mcp list.\n"
    );
    process.exit(0);
  }

  const res = spawnSync("agy", agyArgs, {
    encoding: "utf8",
    stdio: "inherit",
  });
  if (res.error) {
    process.stderr.write(
      `squad-model-router: failed to run agy mcp add: ${res.error.message}\n`
    );
    process.exit(1);
  }
  process.exit(res.status ?? 0);
}

main();
