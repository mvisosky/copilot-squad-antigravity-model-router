#!/usr/bin/env node
/**
 * Cleanly reverts a Copilot Squad repository from `squad-model-router` back to
 * stock Google Antigravity `invoke_subagent` dispatch.
 *
 * Order matters: when `--uninstall-plugin` is passed, the global plugin is
 * uninstalled *before* `.agents/agents/squad.md` is reverted so the plugin's
 * `PostToolUse` hook cannot re-patch `squad.md`.
 *
 * Steps performed:
 *   1. Verifies `.squad/` or `.agents/agents/squad.md` exists in the repo root.
 *   2. Optionally uninstalls the global plugin (`--uninstall-plugin`), or warns
 *      if it is still installed globally (and reminds about any workspace-local
 *      plugin copy under `.agents/plugins/`).
 *   3. Idempotently reverts `.agents/agents/squad.md` frontmatter and
 *      `## Dispatch adapter: Google Antigravity` back to `invoke_subagent`
 *      (preserving `squad_state` and any other user MCP servers).
 *   4. Removes repo-local router artifacts (`.squad/routing.json`,
 *      `.squad/logs/`, `.squad/.scratch/`, and matching `.gitignore` lines)
 *      unless kept via `--keep-*` flags.
 *   5. Optionally removes global `squad_state` via `agy mcp remove squad_state`
 *      (`--remove-mcp`).
 *   6. Read-only scans `.squad/agents/<member>/charter.md` for `.squad/routing.json`
 *      references and prints a reminder without modifying charters or
 *      `.squad/casting/*`.
 *
 * Flags:
 *   --repo <dir>         Explicit repository root override (default: cwd).
 *   --dry-run            Print planned actions without mutating files or running
 *                        destructive `agy` commands.
 *   --keep-routing       Preserve `.squad/routing.json`.
 *   --keep-logs          Preserve `.squad/logs/` and `.squad/.scratch/`.
 *   --keep-gitignore     Leave `.gitignore` untouched.
 *   --remove-mcp         Also run `agy mcp remove squad_state` if registered.
 *   --uninstall-plugin   Also run `agy plugin uninstall <dirName>` before
 *                        reverting `.agents/agents/squad.md`.
 *   --if-agy-present     Skip `agy` CLI steps cleanly (exit 0) when `agy` is
 *                        not on PATH.
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const START_HEADING = "## Dispatch adapter: Google Antigravity";
const END_HEADING = "## Transport";
const ROUTER_BODY_RE = /\b(?:run_squad_agent|squad-model-router|squad-sdk-router)\b/;

const GLOBAL_PLUGIN_CANDIDATES = [
  "squad-model-router",
  "copilot-squad-antigravity-model-router",
  "squad-sdk-router",
];

const LOCAL_PLUGIN_CANDIDATES = [
  "squad-model-router",
  "squad-sdk-router",
];

const GITIGNORE_REMOVE_SET = new Set([
  "# Squad model router runtime artifacts",
  ".squad/logs/",
  ".squad/.scratch/",
]);

const STOCK_DISPATCH_ADAPTER = [
  "## Dispatch adapter: Google Antigravity",
  "",
  'Delegate specialist work using Antigravity\'s built-in `invoke_subagent` tool (`TypeName: "self"`, with a distinct `Role` such as `"Backend Developer"` and a complete `Prompt` containing the member\'s charter, relevant decisions, deliverables, exclusions, and working directory).',
  "",
  "- **Concurrency:** Issue independent `invoke_subagent` calls in parallel in the same turn when tasks have distinct owners and disjoint file scopes.",
  "- **MCP servers:** `squad_state` is attached via this agent's `mcpServers` frontmatter; specialists use `squad_state_*` and `squad_decide` for runtime state and decisions.",
].join("\n");

function parseArgs(argv) {
  const opts = {
    repo: null,
    dryRun: false,
    keepRouting: false,
    keepLogs: false,
    keepGitignore: false,
    removeMcp: false,
    uninstallPlugin: false,
    ifAgyPresent: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--dry-run") {
      opts.dryRun = true;
    } else if (arg === "--keep-routing") {
      opts.keepRouting = true;
    } else if (arg === "--keep-logs") {
      opts.keepLogs = true;
    } else if (arg === "--keep-gitignore") {
      opts.keepGitignore = true;
    } else if (arg === "--remove-mcp") {
      opts.removeMcp = true;
    } else if (arg === "--uninstall-plugin") {
      opts.uninstallPlugin = true;
    } else if (arg === "--if-agy-present") {
      opts.ifAgyPresent = true;
    } else if (arg === "--repo" && i + 1 < argv.length) {
      opts.repo = argv[i + 1];
      i += 1;
    } else if (arg.startsWith("--repo=")) {
      opts.repo = arg.slice("--repo=".length);
    }
  }
  return opts;
}

function normalizeEol(text, eol) {
  return text.replace(/\r?\n/g, eol);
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

function findGlobalInstalls() {
  const found = [];
  for (const dirName of GLOBAL_PLUGIN_CANDIDATES) {
    const manifestPath = path.join(
      os.homedir(),
      ".gemini",
      "config",
      "plugins",
      dirName,
      "plugin.json"
    );
    if (fs.existsSync(manifestPath)) {
      found.push({ dirName, pluginDir: path.dirname(manifestPath) });
    }
  }
  return found;
}

function findLocalInstalls(repoRoot) {
  const found = [];
  for (const dirName of LOCAL_PLUGIN_CANDIDATES) {
    const pluginDir = path.join(repoRoot, ".agents", "plugins", dirName);
    if (fs.existsSync(pluginDir)) {
      found.push({ dirName, pluginDir });
    }
  }
  return found;
}

function handlePluginStep(repoRoot, opts) {
  const globalInstalls = findGlobalInstalls();
  const localInstalls = findLocalInstalls(repoRoot);

  if (opts.uninstallPlugin) {
    if (opts.dryRun) {
      if (globalInstalls.length === 0) {
        process.stdout.write(
          "uninstall-squad-repo: [dry-run] no global router plugin installation detected.\n"
        );
      } else {
        for (const install of globalInstalls) {
          process.stdout.write(
            `uninstall-squad-repo: [dry-run] would run: agy plugin uninstall ${install.dirName}\n`
          );
        }
      }
    } else if (globalInstalls.length === 0) {
      process.stdout.write(
        "uninstall-squad-repo: no global router plugin installation detected.\n"
      );
    } else if (!isAgyAvailable()) {
      if (opts.ifAgyPresent) {
        process.stdout.write(
          "uninstall-squad-repo: agy CLI not found on PATH; skipping plugin uninstall (--if-agy-present).\n"
        );
      } else {
        process.stderr.write(
          "uninstall-squad-repo: agy CLI not found on PATH. Uninstall manually with `agy plugin uninstall <name>` or pass --if-agy-present.\n"
        );
        process.exit(1);
      }
    } else {
      for (const install of globalInstalls) {
        const res = spawnSync("agy", ["plugin", "uninstall", install.dirName], {
          encoding: "utf8",
          stdio: "inherit",
        });
        if (res.error) {
          process.stderr.write(
            `uninstall-squad-repo: failed to run agy plugin uninstall ${install.dirName}: ${res.error.message}\n`
          );
          process.exit(1);
        }
        if ((res.status ?? 0) !== 0) {
          process.exit(res.status ?? 1);
        }
        process.stdout.write(
          `uninstall-squad-repo: uninstalled global plugin ${install.dirName}.\n`
        );
      }
    }
  } else if (globalInstalls.length > 0) {
    const names = globalInstalls.map((i) => i.dirName).join(", ");
    process.stdout.write(
      `uninstall-squad-repo: reminder: global plugin still installed (${names}). ` +
        "Running `squad upgrade` or `squad client sync` inside an Antigravity agent session will trigger the PostToolUse hook and re-patch squad.md. " +
        `Run \`agy plugin uninstall ${globalInstalls[0].dirName}\` (or re-run with --uninstall-plugin) first.\n`
    );
  }

  for (const local of localInstalls) {
    process.stdout.write(
      `uninstall-squad-repo: reminder: workspace-local plugin directory found at ${local.pluginDir}. Remove it manually if no longer needed.\n`
    );
  }
}

function revertFrontmatter(original, eol) {
  const fmMatch = original.match(/^---(\r?\n)([\s\S]*?)(\r?\n---)/);
  if (!fmMatch) {
    return original;
  }

  const lines = fmMatch[2].split(/\r?\n/).filter((line) => {
    if (/^\s*inheritMcp\s*:\s*true\s*$/.test(line)) {
      return false;
    }
    if (/^\s*inheritCustomizations\s*:\s*true\s*$/.test(line)) {
      return false;
    }
    return true;
  });

  // Restore invoke_subagent into inline tools: [...] if absent (keep call_mcp_tool absent)
  const toolsIdx = lines.findIndex((line) => /^tools\s*:\s*\[.*\]\s*$/.test(line));
  if (toolsIdx !== -1) {
    const match = lines[toolsIdx].match(/^tools\s*:\s*\[(.*)\]\s*$/);
    if (match) {
      const items = match[1]
        .split(",")
        .map((item) => item.trim())
        .filter((item) => item.length > 0 && item !== "call_mcp_tool");
      if (!items.includes("invoke_subagent")) {
        items.push("invoke_subagent");
      }
      lines[toolsIdx] = `tools: [${items.join(", ")}]`;
    }
  }

  // Remove squad_model_router and legacy squad_sdk_router entries under mcpServers:
  const mcpIdx = lines.findIndex((line) => /^mcpServers\s*:/.test(line));
  if (mcpIdx !== -1) {
    let mcpEnd = lines.length;
    for (let i = mcpIdx + 1; i < lines.length; i += 1) {
      if (/^\S/.test(lines[i])) {
        mcpEnd = i;
        break;
      }
    }

    const blocksToRemove = [];
    for (let i = mcpIdx + 1; i < mcpEnd; i += 1) {
      if (
        /^\s*-\s*name:\s*["']?(squad_model_router|squad_sdk_router)["']?\s*$/.test(
          lines[i]
        )
      ) {
        let blockEnd = mcpEnd;
        for (let j = i + 1; j < mcpEnd; j += 1) {
          if (/^\s*-\s*name:/.test(lines[j]) || /^\S/.test(lines[j])) {
            blockEnd = j;
            break;
          }
        }
        blocksToRemove.push([i, blockEnd]);
        i = blockEnd - 1;
      }
    }

    for (let b = blocksToRemove.length - 1; b >= 0; b -= 1) {
      const [start, end] = blocksToRemove[b];
      lines.splice(start, end - start);
    }

    // Recompute mcpEnd and drop mcpServers: key if no entries remain
    let newMcpEnd = lines.length;
    for (let i = mcpIdx + 1; i < lines.length; i += 1) {
      if (/^\S/.test(lines[i])) {
        newMcpEnd = i;
        break;
      }
    }
    const remainingEntries = lines
      .slice(mcpIdx + 1, newMcpEnd)
      .some((line) => /^\s*-\s*name:/.test(line));
    if (!remainingEntries) {
      lines.splice(mcpIdx, newMcpEnd - mcpIdx);
    }
  }

  const newFrontmatter = `---${eol}${lines.join(eol)}${eol}---`;
  return newFrontmatter + original.slice(fmMatch[0].length);
}

function revertSquadFile(repoRoot, dryRun) {
  const squadPath = path.join(repoRoot, ".agents", "agents", "squad.md");
  if (!fs.existsSync(squadPath)) {
    process.stdout.write(
      `uninstall-squad-repo: ${squadPath} not found; skipping squad.md revert.\n`
    );
    return;
  }

  const original = fs.readFileSync(squadPath, "utf8");
  const eol = original.includes("\r\n") ? "\r\n" : "\n";

  let updated = revertFrontmatter(original, eol);

  const startIdx = updated.indexOf(START_HEADING);
  if (startIdx !== -1) {
    const endIdx = updated.indexOf(END_HEADING, startIdx + START_HEADING.length);
    if (endIdx !== -1) {
      const currentBlock = updated.slice(startIdx, endIdx);
      if (ROUTER_BODY_RE.test(currentBlock)) {
        const replacementBlock = `${normalizeEol(STOCK_DISPATCH_ADAPTER, eol)}${eol}${eol}`;
        updated =
          updated.slice(0, startIdx) +
          replacementBlock +
          updated.slice(endIdx);
      }
    }
  }

  if (updated === original) {
    process.stdout.write(
      `uninstall-squad-repo: ${squadPath} is already reverted.\n`
    );
    return;
  }

  if (dryRun) {
    process.stdout.write(
      `uninstall-squad-repo: [dry-run] would revert ${squadPath}\n`
    );
    return;
  }

  fs.writeFileSync(squadPath, updated, "utf8");
  process.stdout.write(
    `uninstall-squad-repo: reverted ${squadPath} to stock invoke_subagent dispatch.\n`
  );
  process.stdout.write(
    "uninstall-squad-repo: tip: after uninstalling the plugin, you can also run `squad client sync` or `npx squad upgrade --client antigravity` to refresh the exact upstream Squad-generated wording.\n"
  );
}

function removePathIfExists(targetPath, { recursive = false, dryRun = false, label }) {
  if (!fs.existsSync(targetPath)) {
    process.stdout.write(
      `uninstall-squad-repo: ${label} not present (${targetPath}).\n`
    );
    return;
  }
  if (dryRun) {
    process.stdout.write(
      `uninstall-squad-repo: [dry-run] would remove ${targetPath}\n`
    );
    return;
  }
  fs.rmSync(targetPath, { recursive, force: true });
  process.stdout.write(`uninstall-squad-repo: removed ${targetPath}\n`);
}

function cleanGitignore(repoRoot, dryRun) {
  const gitignorePath = path.join(repoRoot, ".gitignore");
  if (!fs.existsSync(gitignorePath)) {
    return;
  }
  const existing = fs.readFileSync(gitignorePath, "utf8");
  const eol = existing.includes("\r\n") ? "\r\n" : "\n";
  const hadTrailingNewline = /\r?\n$/.test(existing);
  const rawLines = existing.split(/\r?\n/);
  if (hadTrailingNewline && rawLines.length > 0 && rawLines[rawLines.length - 1] === "") {
    rawLines.pop();
  }

  let removedCount = 0;
  const kept = [];
  for (const line of rawLines) {
    if (GITIGNORE_REMOVE_SET.has(line.trim())) {
      removedCount += 1;
      continue;
    }
    kept.push(line);
  }

  if (removedCount === 0) {
    process.stdout.write(
      "uninstall-squad-repo: no router entries found in .gitignore.\n"
    );
    return;
  }

  // Collapse redundant blank lines left behind (keep at most one consecutive blank line,
  // and trim trailing blank lines introduced by removing the bottom block).
  const cleaned = [];
  for (const line of kept) {
    if (line.trim() === "" && cleaned.length > 0 && cleaned[cleaned.length - 1].trim() === "") {
      continue;
    }
    cleaned.push(line);
  }
  while (cleaned.length > 0 && cleaned[cleaned.length - 1].trim() === "") {
    cleaned.pop();
  }

  const nextContent =
    cleaned.length === 0 ? "" : `${cleaned.join(eol)}${hadTrailingNewline ? eol : ""}`;

  if (dryRun) {
    process.stdout.write(
      `uninstall-squad-repo: [dry-run] would remove ${removedCount} router line(s) from .gitignore.\n`
    );
    return;
  }

  fs.writeFileSync(gitignorePath, nextContent, "utf8");
  process.stdout.write(
    `uninstall-squad-repo: removed ${removedCount} router line(s) from .gitignore.\n`
  );
}

function handleRemoveMcp(opts) {
  if (!opts.removeMcp) {
    return;
  }
  if (opts.dryRun) {
    process.stdout.write(
      "uninstall-squad-repo: [dry-run] would run: agy mcp remove squad_state\n"
    );
    return;
  }
  if (!isAgyAvailable()) {
    if (opts.ifAgyPresent) {
      process.stdout.write(
        "uninstall-squad-repo: agy CLI not found on PATH; skipping squad_state removal (--if-agy-present).\n"
      );
      return;
    }
    process.stderr.write(
      "uninstall-squad-repo: agy CLI not found on PATH. Remove manually with `agy mcp remove squad_state` or pass --if-agy-present.\n"
    );
    process.exit(1);
  }
  if (!isSquadStateRegistered()) {
    process.stdout.write(
      "uninstall-squad-repo: global squad_state MCP server is not registered.\n"
    );
    return;
  }
  const res = spawnSync("agy", ["mcp", "remove", "squad_state"], {
    encoding: "utf8",
    stdio: "inherit",
  });
  if (res.error) {
    process.stderr.write(
      `uninstall-squad-repo: failed to run agy mcp remove squad_state: ${res.error.message}\n`
    );
    process.exit(1);
  }
  if ((res.status ?? 0) !== 0) {
    process.exit(res.status ?? 1);
  }
  process.stdout.write(
    "uninstall-squad-repo: removed global squad_state MCP server.\n"
  );
}

function printCharterReminder(repoRoot) {
  const agentsDir = path.join(repoRoot, ".squad", "agents");
  if (!fs.existsSync(agentsDir)) {
    return;
  }
  let entries;
  try {
    entries = fs.readdirSync(agentsDir, { withFileTypes: true });
  } catch {
    return;
  }

  const matched = [];
  for (const entry of entries) {
    if (!entry.isDirectory()) {
      continue;
    }
    const charterPath = path.join(agentsDir, entry.name, "charter.md");
    if (!fs.existsSync(charterPath)) {
      continue;
    }
    try {
      const text = fs.readFileSync(charterPath, "utf8");
      if (text.includes(".squad/routing.json")) {
        matched.push(path.relative(repoRoot, charterPath));
      }
    } catch {
      // Ignore unreadable charter files during read-only scan.
    }
  }

  if (matched.length > 0) {
    process.stdout.write(
      `uninstall-squad-repo: reminder: the following charter(s) reference .squad/routing.json (not modified; revert their \`## Model\` notes manually if desired): ${matched.join(", ")}\n`
    );
  }
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const repoRoot = opts.repo ? path.resolve(opts.repo) : process.cwd();
  const squadDir = path.join(repoRoot, ".squad");
  const squadMdPath = path.join(repoRoot, ".agents", "agents", "squad.md");

  if (!fs.existsSync(squadDir) && !fs.existsSync(squadMdPath)) {
    process.stderr.write(
      `uninstall-squad-repo: neither .squad/ nor .agents/agents/squad.md found in ${repoRoot}.\n`
    );
    process.exit(1);
  }

  // 1. Uninstall global plugin (or warn) BEFORE reverting squad.md
  handlePluginStep(repoRoot, opts);

  // 2. Revert .agents/agents/squad.md
  revertSquadFile(repoRoot, opts.dryRun);

  // 3. Remove repo-local router artifacts
  if (opts.keepRouting) {
    process.stdout.write(
      "uninstall-squad-repo: preserving .squad/routing.json (--keep-routing).\n"
    );
  } else {
    removePathIfExists(path.join(repoRoot, ".squad", "routing.json"), {
      recursive: false,
      dryRun: opts.dryRun,
      label: ".squad/routing.json",
    });
  }

  if (opts.keepLogs) {
    process.stdout.write(
      "uninstall-squad-repo: preserving .squad/logs/ and .squad/.scratch/ (--keep-logs).\n"
    );
  } else {
    removePathIfExists(path.join(repoRoot, ".squad", "logs"), {
      recursive: true,
      dryRun: opts.dryRun,
      label: ".squad/logs/",
    });
    removePathIfExists(path.join(repoRoot, ".squad", ".scratch"), {
      recursive: true,
      dryRun: opts.dryRun,
      label: ".squad/.scratch/",
    });
  }

  if (opts.keepGitignore) {
    process.stdout.write(
      "uninstall-squad-repo: leaving .gitignore untouched (--keep-gitignore).\n"
    );
  } else {
    cleanGitignore(repoRoot, opts.dryRun);
  }

  // 4. Optional global squad_state MCP removal
  handleRemoveMcp(opts);

  // 5. Read-only charter & Dev Container notes
  printCharterReminder(repoRoot);
  process.stdout.write(
    "uninstall-squad-repo: note: ~/.gemini/antigravity-cli/settings.json (enableTerminalSandbox: false) was left untouched because agy inside Docker Dev Containers still requires it.\n"
  );
  process.stdout.write("uninstall-squad-repo: done.\n");
}

main();
