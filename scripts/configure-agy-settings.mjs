#!/usr/bin/env node
/**
 * Merges `"enableTerminalSandbox": false` into
 * `~/.gemini/antigravity-cli/settings.json` (preserving all existing keys).
 *
 * Useful inside Docker Dev Containers where Docker's default seccomp/namespace
 * restrictions block `agy`'s nested Linux sandbox helper with
 * `fork/exec /usr/local/bin/agy: operation not permitted`.
 *
 * Flags:
 *   --target <path>   Explicit settings.json path override (useful for testing).
 */

import fs from "node:fs";
import os from "node:os";
import path from "node:path";

function parseTargetArg(argv) {
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--target" && i + 1 < argv.length) {
      return path.resolve(argv[i + 1]);
    }
    if (arg.startsWith("--target=")) {
      return path.resolve(arg.slice("--target=".length));
    }
  }
  return path.join(os.homedir(), ".gemini", "antigravity-cli", "settings.json");
}

function main() {
  const target = parseTargetArg(process.argv.slice(2));
  fs.mkdirSync(path.dirname(target), { recursive: true });

  let data = {};
  if (fs.existsSync(target)) {
    const raw = fs.readFileSync(target, "utf8");
    if (raw.trim().length > 0) {
      let parsed;
      try {
        parsed = JSON.parse(raw);
      } catch (err) {
        process.stderr.write(
          `configure-agy-settings: failed to parse ${target}: ${err.message}\n`
        );
        process.exit(1);
      }
      if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
        process.stderr.write(
          `configure-agy-settings: expected JSON object in ${target}\n`
        );
        process.exit(1);
      }
      data = parsed;
    }
  }

  data.enableTerminalSandbox = false;
  fs.writeFileSync(target, `${JSON.stringify(data, null, 2)}\n`, "utf8");
  process.stdout.write(
    `configure-agy-settings: set enableTerminalSandbox=false in ${target}\n`
  );
}

main();
