#!/usr/bin/env node
/**
 * Installs the `squad-model-router` Antigravity plugin globally via
 * `agy plugin install` so it is available across repositories and Dev Containers.
 *
 * Flags:
 *   --source <path|url>  Local plugin directory or Git URL to install from.
 *                        Defaults to this plugin's root directory when run from
 *                        a local clone/repo, or https://github.com/mvisosky/copilot-squad-antigravity-model-router
 *                        when run from the global ~/.gemini/config/plugins/ install
 *                        (so `--force` refreshes from GitHub instead of a deleted path).
 *   --if-agy-present     Exit 0 cleanly when `agy` is not on PATH.
 *   --dry-run            Print the resolved command without executing it.
 *   --force              Reinstall even if already installed globally.
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(SCRIPT_DIR, "..");
const DEFAULT_PLUGIN_NAME = "squad-model-router";
const DEFAULT_REPO_URL =
  "https://github.com/mvisosky/copilot-squad-antigravity-model-router";

function parseArgs(argv) {
  const opts = {
    source: null,
    ifAgyPresent: false,
    dryRun: false,
    force: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--if-agy-present") {
      opts.ifAgyPresent = true;
    } else if (arg === "--dry-run") {
      opts.dryRun = true;
    } else if (arg === "--force") {
      opts.force = true;
    } else if (arg === "--source" && i + 1 < argv.length) {
      opts.source = argv[i + 1];
      i += 1;
    } else if (arg.startsWith("--source=")) {
      opts.source = arg.slice("--source=".length);
    }
  }
  return opts;
}

function isInsideGlobalPluginsDir(dirPath) {
  const pluginsRoot = path.resolve(
    path.join(os.homedir(), ".gemini", "config", "plugins")
  );
  const resolved = path.resolve(dirPath);
  const normalize = (p) =>
    process.platform === "win32" ? p.toLowerCase() : p;
  const normRoot = normalize(pluginsRoot);
  const normTarget = normalize(resolved);
  return normTarget === normRoot || normTarget.startsWith(normRoot + path.sep);
}

function resolveDefaultSource() {
  if (
    fs.existsSync(path.join(PLUGIN_ROOT, "plugin.json")) &&
    !isInsideGlobalPluginsDir(PLUGIN_ROOT)
  ) {
    return PLUGIN_ROOT;
  }
  return DEFAULT_REPO_URL;
}

function readPluginNameFromSource(source) {
  if (/^https?:\/\//i.test(source)) {
    return DEFAULT_PLUGIN_NAME;
  }
  const manifestPath = path.join(source, "plugin.json");
  if (!fs.existsSync(manifestPath)) {
    return DEFAULT_PLUGIN_NAME;
  }
  try {
    const data = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
    if (data && typeof data.name === "string" && data.name.trim().length > 0) {
      return data.name.trim();
    }
  } catch {
    // Fall back to default plugin name.
  }
  return DEFAULT_PLUGIN_NAME;
}

function findGlobalInstall(pluginName) {
  const candidates = [
    pluginName,
    DEFAULT_PLUGIN_NAME,
    "copilot-squad-antigravity-model-router",
  ];
  const unique = [...new Set(candidates)];
  for (const dirName of unique) {
    const manifestPath = path.join(
      os.homedir(),
      ".gemini",
      "config",
      "plugins",
      dirName,
      "plugin.json"
    );
    if (fs.existsSync(manifestPath)) {
      return { dirName, pluginDir: path.dirname(manifestPath) };
    }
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

function formatArgForDisplay(arg) {
  if (/[\s"'$`\\]/.test(arg)) {
    return JSON.stringify(arg);
  }
  return arg;
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const source = opts.source ?? resolveDefaultSource();
  const pluginName = readPluginNameFromSource(source);
  const existing = findGlobalInstall(pluginName);
  const installArgs = ["plugin", "install", source];

  if (opts.dryRun) {
    const rendered = ["agy", ...installArgs].map(formatArgForDisplay).join(" ");
    process.stdout.write(`${rendered}\n`);
    process.exit(0);
  }

  if (!isAgyAvailable()) {
    if (opts.ifAgyPresent) {
      process.stdout.write(
        "install-router-plugin: agy CLI not found on PATH; skipping plugin install.\n"
      );
      process.exit(0);
    }
    process.stderr.write(
      "install-router-plugin: agy CLI not found on PATH. Install Antigravity CLI and re-run.\n"
    );
    process.exit(1);
  }

  if (existing && !opts.force) {
    process.stdout.write(
      `install-router-plugin: ${existing.dirName} is already installed at ${existing.pluginDir}.\n`
    );
    process.exit(0);
  }

  if (existing && opts.force) {
    const uninstallRes = spawnSync("agy", ["plugin", "uninstall", existing.dirName], {
      encoding: "utf8",
      stdio: "inherit",
    });
    if (uninstallRes.error) {
      process.stderr.write(
        `install-router-plugin: failed to run agy plugin uninstall: ${uninstallRes.error.message}\n`
      );
      process.exit(1);
    }
    if ((uninstallRes.status ?? 0) !== 0) {
      process.exit(uninstallRes.status ?? 1);
    }
  }

  const installRes = spawnSync("agy", installArgs, {
    encoding: "utf8",
    stdio: "inherit",
  });
  if (installRes.error) {
    process.stderr.write(
      `install-router-plugin: failed to run agy plugin install: ${installRes.error.message}\n`
    );
    process.exit(1);
  }
  process.exit(installRes.status ?? 0);
}

main();
