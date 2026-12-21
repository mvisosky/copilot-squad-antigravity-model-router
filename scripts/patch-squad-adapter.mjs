#!/usr/bin/env node
/**
 * Idempotently patches both the YAML frontmatter and the
 * `## Dispatch adapter: Google Antigravity` section in `.agents/agents/squad.md`
 * using `templates/antigravity-dispatch-adapter.md`.
 *
 * Uses a cross-platform portable `node -e` launcher for `squad_model_router`
 * so committed `.agents/agents/squad.md` files never contain machine-specific
 * or OS-specific absolute paths.
 *
 * Flags:
 *   --check        Exit 0 if already patched, 1 otherwise (writes nothing).
 *   --repo <dir>   Explicit repository root override.
 *   --from-hook    Antigravity PostToolUse hook mode: reads JSON from stdin,
 *                  re-patches and syncs `.squad/routing.json` from `.squad/team.md`
 *                  when `squad init`, `squad cast`, `squad upgrade`, or
 *                  `squad client sync` was run, writes strict `{}` to stdout,
 *                  and always exits 0.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { syncRoutingFromTeam } from "./sync-routing-members.mjs";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(SCRIPT_DIR, "..");
const TEMPLATE_PATH = path.join(
  PLUGIN_ROOT,
  "templates",
  "antigravity-dispatch-adapter.md"
);

const START_HEADING = "## Dispatch adapter: Google Antigravity";
const END_HEADING = "## Transport";
const SQUAD_LIFECYCLE_RE = /\b(?:squad|squad\.mjs)\s+(init|cast|upgrade|client\s+sync)\b/i;

const PORTABLE_ROUTER_LAUNCHER =
  "const cp=require('child_process'),f=require('fs'),o=require('os'),p=require('path');" +
  "let r=process.cwd();for(let d=r;;d=p.dirname(d)){" +
  "if(f.existsSync(p.join(d,'.git'))||f.existsSync(p.join(d,'.squad'))){r=d;break}" +
  "if(p.dirname(d)===d)break}" +
  "const c=[p.join(r,'.agents','plugins','squad-model-router','router')," +
  "p.join(r,'.agents','plugins','copilot-squad-antigravity-model-router','router')," +
  "p.join(o.homedir(),'.gemini','config','plugins','squad-model-router','router')," +
  "p.join(o.homedir(),'.gemini','config','plugins','copilot-squad-antigravity-model-router','router')]" +
  ".find(x=>f.existsSync(p.join(x,'pyproject.toml')));" +
  "if(!c){console.error('squad-model-router: router directory not found. Install the plugin with: agy plugin install https://github.com/mvisosky/copilot-squad-antigravity-model-router');process.exit(1)}" +
  "const res=cp.spawnSync('uvx',['--from',c,'squad-model-router'],{stdio:'inherit'});" +
  "if(res.error){console.error('squad-model-router: failed to run uvx: '+res.error.message);process.exit(1)}" +
  "process.exit(res.status??1);";

function parseArgs(argv) {
  const opts = { check: false, fromHook: false, repo: null };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--check") {
      opts.check = true;
    } else if (arg === "--from-hook") {
      opts.fromHook = true;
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

function normalizeEol(text, eol) {
  return text.replace(/\r?\n/g, eol);
}

function patchFrontmatter(original, eol) {
  const fmMatch = original.match(/^---(\r?\n)([\s\S]*?)(\r?\n---)/);
  if (!fmMatch) {
    return original;
  }

  const lines = fmMatch[2].split(/\r?\n/);

  // a) Ensure inheritMcp: true
  const inheritMcpIdx = lines.findIndex((line) => /^inheritMcp\s*:/.test(line));
  let insertedAfterIdx = -1;
  if (inheritMcpIdx !== -1) {
    lines[inheritMcpIdx] = "inheritMcp: true";
    insertedAfterIdx = inheritMcpIdx;
  } else {
    const subagentIdx = lines.findIndex((line) => /^subagent\s*:/.test(line));
    const mainAgentIdx = lines.findIndex((line) => /^mainAgent\s*:/.test(line));
    const anchorIdx = subagentIdx !== -1 ? subagentIdx : mainAgentIdx;
    if (anchorIdx !== -1) {
      lines.splice(anchorIdx + 1, 0, "inheritMcp: true");
      insertedAfterIdx = anchorIdx + 1;
    } else {
      lines.push("inheritMcp: true");
      insertedAfterIdx = lines.length - 1;
    }
  }

  // b) Ensure inheritCustomizations: true
  const inheritCustIdx = lines.findIndex((line) =>
    /^inheritCustomizations\s*:/.test(line)
  );
  if (inheritCustIdx !== -1) {
    lines[inheritCustIdx] = "inheritCustomizations: true";
  } else {
    lines.splice(insertedAfterIdx + 1, 0, "inheritCustomizations: true");
  }

  // c) Update inline tools: [...] list: remove invoke_subagent and call_mcp_tool
  // (Antigravity auto-wires MCP tool invocation from mcpServers / inheritMcp)
  const toolsIdx = lines.findIndex((line) => /^tools\s*:\s*\[.*\]\s*$/.test(line));
  if (toolsIdx !== -1) {
    const match = lines[toolsIdx].match(/^tools\s*:\s*\[(.*)\]\s*$/);
    if (match) {
      const items = match[1]
        .split(",")
        .map((item) => item.trim())
        .filter(
          (item) =>
            item.length > 0 &&
            item !== "invoke_subagent" &&
            item !== "call_mcp_tool"
        );
      lines[toolsIdx] = `tools: [${items.join(", ")}]`;
    }
  }

  // d) Ensure mcpServers contains squad_model_router (migrating any legacy squad_sdk_router)
  const routerEntry = [
    "  - name: squad_model_router",
    '    command: "node"',
    `    args: ["-e", ${JSON.stringify(PORTABLE_ROUTER_LAUNCHER)}]`,
    "    timeoutSeconds: 600",
  ];

  const mcpIdx = lines.findIndex((line) => /^mcpServers\s*:/.test(line));
  if (mcpIdx !== -1) {
    let mcpEnd = lines.length;
    for (let i = mcpIdx + 1; i < lines.length; i += 1) {
      if (/^\S/.test(lines[i])) {
        mcpEnd = i;
        break;
      }
    }

    // Collect any existing squad_model_router or legacy squad_sdk_router blocks
    const blocks = [];
    for (let i = mcpIdx + 1; i < mcpEnd; i += 1) {
      if (/^\s*-\s*name:\s*["']?(squad_model_router|squad_sdk_router)["']?\s*$/.test(lines[i])) {
        let blockEnd = mcpEnd;
        for (let j = i + 1; j < mcpEnd; j += 1) {
          if (/^\s*-\s*name:/.test(lines[j])) {
            blockEnd = j;
            break;
          }
        }
        blocks.push([i, blockEnd]);
        i = blockEnd - 1;
      }
    }

    if (blocks.length > 0) {
      // Replace the first matching block and remove any additional legacy duplicates
      for (let b = blocks.length - 1; b >= 1; b -= 1) {
        const [start, end] = blocks[b];
        lines.splice(start, end - start);
      }
      const [firstStart, firstEnd] = blocks[0];
      lines.splice(firstStart, firstEnd - firstStart, ...routerEntry);
    } else {
      lines.splice(mcpEnd, 0, ...routerEntry);
    }
  } else {
    lines.push("mcpServers:", ...routerEntry);
  }

  const newFrontmatter = `---${eol}${lines.join(eol)}${eol}---`;
  return newFrontmatter + original.slice(fmMatch[0].length);
}

function patchSquadFile(repoRoot, checkOnly) {
  const squadPath = path.join(repoRoot, ".agents", "agents", "squad.md");
  if (!fs.existsSync(squadPath)) {
    return { status: "missing", squadPath };
  }

  const templateRaw = fs.readFileSync(TEMPLATE_PATH, "utf8").trimEnd();
  const original = fs.readFileSync(squadPath, "utf8");
  const eol = original.includes("\r\n") ? "\r\n" : "\n";

  const withFrontmatter = patchFrontmatter(original, eol);

  const startIdx = withFrontmatter.indexOf(START_HEADING);
  if (startIdx === -1) {
    return { status: "no_start_heading", squadPath };
  }

  const endIdx = withFrontmatter.indexOf(
    END_HEADING,
    startIdx + START_HEADING.length
  );
  if (endIdx === -1) {
    return { status: "no_end_heading", squadPath };
  }

  const replacementBlock = `${normalizeEol(templateRaw, eol)}${eol}${eol}`;
  const updated =
    withFrontmatter.slice(0, startIdx) +
    replacementBlock +
    withFrontmatter.slice(endIdx);

  if (updated === original) {
    return { status: "up_to_date", squadPath };
  }

  if (checkOnly) {
    return { status: "out_of_date", squadPath };
  }

  fs.writeFileSync(squadPath, updated, "utf8");
  return { status: "patched", squadPath };
}

function readStdinSync() {
  try {
    return fs.readFileSync(0, "utf8");
  } catch {
    return "";
  }
}

function runHookMode() {
  try {
    const raw = readStdinSync().trim();
    if (raw) {
      const payload = JSON.parse(raw);
      const args = payload?.toolCall?.args ?? {};
      const cmdLine = String(args.CommandLine ?? args.command ?? "");
      if (SQUAD_LIFECYCLE_RE.test(cmdLine)) {
        const startDir =
          payload?.cwd ||
          (Array.isArray(payload?.workspacePaths) && payload.workspacePaths[0]) ||
          process.cwd();
        const repoRoot = findRepoRoot(startDir);
        const result = patchSquadFile(repoRoot, false);
        if (result.status === "patched") {
          process.stderr.write(
            `squad-model-router: re-applied Antigravity dispatch adapter to ${result.squadPath}\n`
          );
        }
        const syncResult = syncRoutingFromTeam(repoRoot, { dryRun: false });
        if (syncResult.status === "created" || syncResult.status === "updated") {
          const addedSummary =
            syncResult.added.length > 0
              ? ` (added: ${syncResult.added.map((m) => `${m.slug}=${m.model}/${m.thinking}`).join(", ")})`
              : "";
          process.stderr.write(
            `squad-model-router: ${syncResult.status} ${syncResult.path}${addedSummary}\n`
          );
        }
      }
    }
  } catch (err) {
    process.stderr.write(
      `squad-model-router hook warning: ${err.message}\n`
    );
  }
  process.stdout.write("{}\n");
  process.exit(0);
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.fromHook) {
    runHookMode();
    return;
  }

  const repoRoot = opts.repo ? path.resolve(opts.repo) : findRepoRoot(process.cwd());
  const result = patchSquadFile(repoRoot, opts.check);

  switch (result.status) {
    case "up_to_date":
      process.stdout.write(
        `squad-model-router: ${result.squadPath} dispatch adapter is already up to date.\n`
      );
      process.exit(0);
      break;
    case "patched":
      process.stdout.write(
        `squad-model-router: patched ${result.squadPath} dispatch adapter.\n`
      );
      process.exit(0);
      break;
    case "out_of_date":
      process.stderr.write(
        `squad-model-router: ${result.squadPath} dispatch adapter is out of date. Run patch-squad-adapter.mjs to update.\n`
      );
      process.exit(1);
      break;
    case "missing":
      process.stderr.write(
        `squad-model-router: ${result.squadPath} not found.\n`
      );
      process.exit(1);
      break;
    default:
      process.stderr.write(
        `squad-model-router: could not locate dispatch adapter section in ${result.squadPath} (${result.status}).\n`
      );
      process.exit(1);
  }
}

main();
