#!/usr/bin/env node
/**
 * Discovers cast members from `.squad/team.md` (`## Members` table) and
 * idempotently creates or updates `.squad/routing.json` with role-based
 * starting routes without ever overwriting existing member entries.
 *
 * Flags:
 *   --repo <dir>   Explicit repository root override (default: cwd).
 *   --dry-run      Print what would be created or appended without writing.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(SCRIPT_DIR, "..");
const DEFAULT_ROUTING_TEMPLATE = path.join(
  PLUGIN_ROOT,
  "templates",
  "routing.default.json"
);

function parseArgs(argv) {
  const opts = { repo: null, dryRun: false };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--dry-run") {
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

function normalizeSlug(name) {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

function splitMarkdownRow(line) {
  const trimmed = line.trim();
  if (!trimmed.startsWith("|")) {
    return null;
  }
  const inner = trimmed.endsWith("|")
    ? trimmed.slice(1, -1)
    : trimmed.slice(1);
  return inner.split("|").map((cell) => cell.trim());
}

function isSeparatorRow(cells) {
  return cells.length > 0 && cells.every((cell) => /^:?-{2,}:?$/.test(cell));
}

/**
 * Parse the `## Members` markdown table from `.squad/team.md`.
 * Skips header, separator, empty, `@copilot`, and human-only rows.
 */
export function parseTeamMembers(teamMdPath) {
  if (!fs.existsSync(teamMdPath)) {
    return [];
  }
  const content = fs.readFileSync(teamMdPath, "utf8");
  const lines = content.split(/\r?\n/);

  let inMembers = false;
  let headerSeen = false;
  const members = [];

  for (const line of lines) {
    if (/^##\s+Members\s*$/i.test(line.trim())) {
      inMembers = true;
      headerSeen = false;
      continue;
    }
    if (inMembers && /^##\s+/.test(line.trim())) {
      break;
    }
    if (!inMembers) {
      continue;
    }

    const cells = splitMarkdownRow(line);
    if (!cells || cells.length < 2) {
      continue;
    }
    if (isSeparatorRow(cells)) {
      headerSeen = true;
      continue;
    }
    if (!headerSeen) {
      if (cells[0].toLowerCase() === "name") {
        continue;
      }
      headerSeen = true;
    }

    const name = (cells[0] ?? "").replace(/[`*_]/g, "").trim();
    const role = (cells[1] ?? "").replace(/[`*_]/g, "").trim();
    const charter = (cells[2] ?? "").replace(/[`*_]/g, "").trim();
    const status = (cells[3] ?? "").trim();

    if (!name) {
      continue;
    }
    // Skip GitHub @copilot coding agent and human-only rows
    if (name.startsWith("@copilot") || /\bcoding agent\b/i.test(role)) {
      continue;
    }
    if (/\bhuman\b/i.test(role) || /\bhuman\b/i.test(status)) {
      continue;
    }

    const charterMatch = charter.match(/\.squad\/agents\/([^/\\]+)\/charter\.md/i);
    const slug = charterMatch ? charterMatch[1].toLowerCase() : normalizeSlug(name);
    if (!slug) {
      continue;
    }

    members.push({ slug, name, role });
  }

  return members;
}

/**
 * Assign a sensible starting Gemini model + thinking level from a role string.
 */
export function inferRouteForRole(role, defaultEntry = { model: "gemini-4-hydrogen", thinking: "MEDIUM" }) {
  const r = String(role ?? "").toLowerCase();

  if (/\b(architect|lead|principal|staff|security|reviewer)\b/.test(r)) {
    return {
      model: "gemini-4-carbon",
      thinking: "HIGH",
      notes: `Auto-assigned from team.md role "${role}" (clamped to HIGH max).`,
    };
  }
  if (/\b(qa|test|tester|testing|sdet|quality|verification)\b/.test(r)) {
    return {
      model: "gemini-helium",
      thinking: "MEDIUM",
      notes: `Auto-assigned from team.md role "${role}".`,
    };
  }
  if (/\b(devops|sre|site reliability|infrastructure|infra|platform|cloud|release|ci\/cd|ci|ops)\b/.test(r)) {
    return {
      model: "gemini-4-hydrogen",
      thinking: "HIGH",
      notes: `Auto-assigned from team.md role "${role}".`,
    };
  }
  if (/\b(docs|documentation|writer|devrel|scribe|changelog)\b/.test(r)) {
    return {
      model: "gemini-helium",
      thinking: "LOW",
      notes: `Auto-assigned from team.md role "${role}".`,
    };
  }
  if (/\b(backend|frontend|full[- ]?stack|engineer|developer|mobile|api|data|ml)\b/.test(r)) {
    return {
      model: "gemini-4-neon",
      thinking: "HIGH",
      notes: `Auto-assigned from team.md role "${role}" (supports XHIGH override).`,
    };
  }

  return {
    model: defaultEntry.model ?? "gemini-4-hydrogen",
    thinking: defaultEntry.thinking ?? "MEDIUM",
    notes: role
      ? `Auto-assigned default route from team.md role "${role}".`
      : "Auto-assigned default route from team.md.",
  };
}

/**
 * Resolve the effective `.squad` directory, honoring `.squad/config.json`'s
 * `teamRoot` for linked team repositories.
 */
export function resolveTeamSquadDir(repoRoot) {
  const localSquadDir = path.resolve(repoRoot, ".squad");
  const configPath = path.join(localSquadDir, "config.json");
  if (!fs.existsSync(configPath)) {
    return localSquadDir;
  }
  let config;
  try {
    config = JSON.parse(fs.readFileSync(configPath, "utf8"));
  } catch {
    return localSquadDir;
  }
  const teamRoot = config?.teamRoot;
  if (typeof teamRoot !== "string") {
    return localSquadDir;
  }
  const trimmed = teamRoot.trim();
  if (!trimmed || trimmed === ".") {
    return localSquadDir;
  }
  const candidate = path.isAbsolute(trimmed)
    ? path.resolve(trimmed)
    : path.resolve(repoRoot, trimmed);
  if (fs.existsSync(path.join(candidate, ".squad"))) {
    return path.resolve(candidate, ".squad");
  }
  if (
    path.basename(candidate) === ".squad" ||
    fs.existsSync(path.join(candidate, "team.md")) ||
    fs.existsSync(path.join(candidate, "agents"))
  ) {
    return candidate;
  }
  return path.resolve(candidate, ".squad");
}

/**
 * Create `.squad/routing.json` (if missing) and/or append any newly cast members
 * discovered from `.squad/team.md` without overwriting existing entries.
 */
export function syncRoutingFromTeam(repoRoot, { dryRun = false } = {}) {
  const squadDir = path.join(repoRoot, ".squad");
  if (!fs.existsSync(squadDir)) {
    return { status: "no_squad_dir", path: null, added: [] };
  }

  const teamSquadDir = resolveTeamSquadDir(repoRoot);
  const routingPath = path.join(squadDir, "routing.json");
  const teamMdPath = path.join(teamSquadDir, "team.md");
  const discovered = parseTeamMembers(teamMdPath);

  let config;
  let existed = false;
  if (fs.existsSync(routingPath)) {
    existed = true;
    config = JSON.parse(fs.readFileSync(routingPath, "utf8"));
  } else {
    config = JSON.parse(fs.readFileSync(DEFAULT_ROUTING_TEMPLATE, "utf8"));
  }

  if (!config.members || typeof config.members !== "object" || Array.isArray(config.members)) {
    config.members = {};
  }

  const existingKeys = new Set(
    Object.keys(config.members).map((k) => k.trim().toLowerCase())
  );
  const defaultEntry =
    config.default && typeof config.default === "object"
      ? config.default
      : { model: "gemini-4-hydrogen", thinking: "MEDIUM" };

  const added = [];
  for (const member of discovered) {
    if (existingKeys.has(member.slug)) {
      continue;
    }
    const route = inferRouteForRole(member.role, defaultEntry);
    config.members[member.slug] = route;
    existingKeys.add(member.slug);
    added.push({ ...member, model: route.model, thinking: route.thinking });
  }

  if (existed && added.length === 0) {
    return { status: "up_to_date", path: routingPath, added: [] };
  }

  if (!dryRun) {
    fs.writeFileSync(routingPath, `${JSON.stringify(config, null, 2)}\n`, "utf8");
  }

  return {
    status: existed ? "updated" : "created",
    path: routingPath,
    added,
  };
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const repoRoot = opts.repo ? path.resolve(opts.repo) : process.cwd();
  const result = syncRoutingFromTeam(repoRoot, { dryRun: opts.dryRun });
  const prefix = opts.dryRun ? "[dry-run] " : "";

  if (result.status === "no_squad_dir") {
    process.stderr.write(
      `sync-routing-members: no .squad/ directory found in ${repoRoot}.\n`
    );
    process.exit(1);
  }

  if (result.status === "up_to_date") {
    process.stdout.write(
      `sync-routing-members: ${result.path} is already up to date with .squad/team.md.\n`
    );
    process.exit(0);
  }

  const verb = result.status === "created" ? "created" : "updated";
  process.stdout.write(
    `sync-routing-members: ${prefix}${verb} ${result.path}` +
      (result.added.length > 0
        ? ` (added: ${result.added.map((m) => `${m.slug}=${m.model}/${m.thinking}`).join(", ")})`
        : " (universal defaults only; no cast members in team.md yet)") +
      ".\n"
  );
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main();
}
