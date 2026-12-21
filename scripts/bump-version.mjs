#!/usr/bin/env node
/**
 * Updates the plugin version in `plugin.json` and `router/pyproject.toml`
 * in lockstep and refreshes `router/uv.lock` via `uv lock`.
 *
 * Usage:
 *   node scripts/bump-version.mjs <major.minor.patch> [--dry-run] [--no-lock]
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(SCRIPT_DIR, "..");
const MANIFEST_PATH = path.join(PLUGIN_ROOT, "plugin.json");
const PYPROJECT_PATH = path.join(PLUGIN_ROOT, "router", "pyproject.toml");
const ROUTER_DIR = path.join(PLUGIN_ROOT, "router");
const SEMVER_RE = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$/;

function parseArgs(argv) {
  const opts = { version: null, dryRun: false, noLock: false };
  for (const arg of argv) {
    if (arg === "--dry-run") {
      opts.dryRun = true;
    } else if (arg === "--no-lock") {
      opts.noLock = true;
    } else if (!arg.startsWith("-") && opts.version === null) {
      opts.version = arg;
    }
  }
  return opts;
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (!opts.version || !SEMVER_RE.test(opts.version)) {
    process.stderr.write(
      "Usage: node scripts/bump-version.mjs <major.minor.patch> [--dry-run] [--no-lock]\n"
    );
    process.exit(1);
  }

  const manifestRaw = fs.readFileSync(MANIFEST_PATH, "utf8");
  const manifest = JSON.parse(manifestRaw);
  const oldManifestVersion = manifest.version;
  manifest.version = opts.version;
  const manifestEol = manifestRaw.includes("\r\n") ? "\r\n" : "\n";
  const newManifestRaw =
    JSON.stringify(manifest, null, 2).replace(/\n/g, manifestEol) +
    (manifestRaw.endsWith("\n") ? manifestEol : "");

  const pyprojectRaw = fs.readFileSync(PYPROJECT_PATH, "utf8");
  const versionLineRe = /^(version\s*=\s*")([^"]+)(")/m;
  const pyprojectMatch = pyprojectRaw.match(versionLineRe);
  if (!pyprojectMatch) {
    process.stderr.write(
      `bump-version: could not find version field in ${PYPROJECT_PATH}\n`
    );
    process.exit(1);
  }
  const oldPyprojectVersion = pyprojectMatch[2];
  const newPyprojectRaw = pyprojectRaw.replace(
    versionLineRe,
    `$1${opts.version}$3`
  );

  if (opts.dryRun) {
    process.stdout.write(
      `[dry-run] plugin.json: ${oldManifestVersion} -> ${opts.version}\n` +
        `[dry-run] router/pyproject.toml: ${oldPyprojectVersion} -> ${opts.version}\n` +
        (opts.noLock
          ? "[dry-run] skipping uv lock (--no-lock)\n"
          : "[dry-run] would run: uv lock --directory router\n")
    );
    return;
  }

  fs.writeFileSync(MANIFEST_PATH, newManifestRaw, "utf8");
  fs.writeFileSync(PYPROJECT_PATH, newPyprojectRaw, "utf8");
  process.stdout.write(
    `plugin.json: ${oldManifestVersion} -> ${opts.version}\n` +
      `router/pyproject.toml: ${oldPyprojectVersion} -> ${opts.version}\n`
  );

  if (opts.noLock) {
    process.stdout.write("Skipping uv lock (--no-lock).\n");
    return;
  }

  const res = spawnSync("uv", ["lock", "--directory", ROUTER_DIR], {
    stdio: "inherit",
  });
  if (res.error) {
    process.stderr.write(
      `bump-version: warning: could not run 'uv lock' (${res.error.message}). Run 'uv lock --directory router' manually.\n`
    );
    return;
  }
  if ((res.status ?? 0) !== 0) {
    process.exit(res.status ?? 1);
  }
}

main();
