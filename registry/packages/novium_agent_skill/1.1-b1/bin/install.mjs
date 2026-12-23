#!/usr/bin/env node
/**
 * NOVIUM PACK INSTALLER
 * Reads novium.json for skill packs, links agent mirrors, installs hooks,
 * sets up the memory store. Modeled on gskills' install.mjs and gstack's ./setup.
 *
 * Usage:
 *   node bin/install.mjs                      # default pack (core) into this project
 *   node bin/install.mjs --pack design,release
 *   node bin/install.mjs --target <dir>       # install the skill into another project
 *   node bin/install.mjs --hooks              # install ~/.claude/settings.json hooks
 *   node bin/install.mjs --all                # every pack + hooks + memory
 */
import { existsSync, mkdirSync, writeFileSync, readFileSync, cpSync, realpathSync } from "node:fs";
import { join, dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { execSync } from "node:child_process";

// The skill payload lives next to this script (works from a clone, an npm
// install, or NUPM's .novium/skills store), not in whatever cwd we are run from.
const SOURCE_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const NOVIUM_JSON = join(SOURCE_ROOT, "novium.json");
const SKILL_HARNESS = join(SOURCE_ROOT, ".skill", "skill_harness.py");
const INSTALL_HOOKS = join(SOURCE_ROOT, "bin", "install-hooks.py");

const novium = JSON.parse(readFileSync(NOVIUM_JSON, "utf8"));
const SKILLS_CFG = (novium.ecosystem || {}).skills || {};
const PACKS = SKILLS_CFG.packs || ["core"];
const CORE = SKILLS_CFG.core || [];
const SPECIALISTS = SKILLS_CFG.specialists || [];
const OPT_IN = SKILLS_CFG.opt_in || [];

const ALL_SKILLS = [...CORE, ...SPECIALISTS, ...OPT_IN];

let packArg = null;
let installHooks = false;
let allMode = false;
let targetArg = null;
let syncOnly = false;
let detectFlag = false;

for (let i = 2; i < process.argv.length; i++) {
  const a = process.argv[i];
  if (a === "--pack" && process.argv[i + 1]) { packArg = process.argv[++i].split(","); }
  else if (a === "--target" && process.argv[i + 1]) { targetArg = process.argv[++i]; }
  else if (a === "--hooks") installHooks = true;
  else if (a === "--sync") syncOnly = true;
  else if (a === "--detect") detectFlag = true;
  else if (a === "--all") { allMode = true; packArg = [...PACKS]; installHooks = true; }
  else if (a === "--help" || a === "-h") {
    console.log("Usage: node bin/install.mjs [--pack <pack1,pack2>] [--target <dir>] [--hooks] [--all]");
    console.log("       node bin/install.mjs --sync [--detect] [--target <dir>]");
    console.log("Packs:", PACKS.join(", "));
    process.exit(0);
  }
}

const TARGET = resolve(targetArg || process.cwd());
const IN_PLACE = safeRealpath(TARGET) === safeRealpath(SOURCE_ROOT);

function safeRealpath(p) {
  try { return realpathSync(p); } catch { return p; }
}

const IS_WIN = process.platform === "win32";
const PY = process.env.NOVIUM_PYTHON || (IS_WIN ? "py" : "python3");
const PY_ARGS = (PY === "py" && IS_WIN) ? ["-3"] : [];

function run(cmd, args, opts = {}) {
  try {
    const quote = (a) => /[\s"&|<>^]/.test(String(a)) ? `"${String(a)}"` : String(a);
    const line = [cmd, ...args].map(quote).join(" ");
    execSync(line, { stdio: opts.stdio || "inherit", cwd: SOURCE_ROOT });
  } catch (e) {
    console.error(`⛔ command failed: ${cmd} ${args.join(" ")}`);
    process.exit(1);
  }
}

function resolvePacks(packs) {
  const skills = new Set(CORE);
  for (const p of packs) {
    if (!PACKS.includes(p)) {
      console.warn(`⚠️ unknown pack: ${p}`);
      continue;
    }
    // pack -> skills mapping (conventional: pack name maps to specialist subset)
    const packSkills = {
      core: CORE,
      design: ["ceo-review", "eng-review"],
      release: ["ship", "review"],
      ops: ["qa"],
      "dev-tools": ["plan", "delegate"],
      gbrain: ["context-save", "context-restore"],
      full: ALL_SKILLS,
    }[p] || [];
    for (const s of packSkills) skills.add(s);
  }
  return [...skills];
}

const packs = allMode ? [...PACKS] : (packArg || ["core"]);
const skills = resolvePacks(packs);

// --sync [--detect]: refresh mirrors only (into --target or the checkout).
if (syncOnly) {
  const args = [SKILL_HARNESS, "--sync"];
  if (detectFlag) args.push("--detect");
  if (!IN_PLACE) args.push("--target", TARGET);
  run(PY, [...PY_ARGS, ...args]);
  process.exit(0);
}

console.log(`Novium Skill System installer v${novium.version}`);
console.log(`Packs: ${packs.join(", ")}`);
console.log(`Skills: ${skills.join(", ")}`);
console.log(`Target: ${TARGET}${IN_PLACE ? " (skill checkout)" : ""}`);

// 0. When installing into another project, materialize the skill payload
//    (.skill core, router, specialists, route scorer, harness) there first.
const SKIP_NAMES = new Set(["__pycache__", "skill_report.json", "stress_report.json", "prompt_cache.json"]);
if (!IN_PLACE) {
  cpSync(join(SOURCE_ROOT, ".skill"), join(TARGET, ".skill"), {
    recursive: true,
    force: true,
    filter: (src) => {
      const base = src.split(/[\\/]/).pop();
      return !SKIP_NAMES.has(base) && !base.endsWith(".pyc");
    },
  });
  console.log(`✅ skill payload → ${join(TARGET, ".skill")}`);
}

// 1. Sync agent mirrors.
//    - In-place (skill checkout): refresh only mirrors for agents present.
//    - Target install: write every agent mirror so the skill auto-loads no
//      matter which agent opens the project next.
if (IN_PLACE) {
  run(PY, [...PY_ARGS, SKILL_HARNESS, "--sync", "--detect"]);
} else {
  run(PY, [...PY_ARGS, SKILL_HARNESS, "--sync", "--target", TARGET]);
}

// 2. Install hooks if requested
if (installHooks) {
  run(PY, [...PY_ARGS, INSTALL_HOOKS]);
}

// 3. Set up memory store
const memDir = join(TARGET, ".novium", "memory");
mkdirSync(memDir, { recursive: true });
const files = {
  "index.md": "# Novium Memory Index\n\nAuto-generated. Do not edit by hand.\n",
  "decisions.md": "# Novium Decisions\n\nDated decision log. Append-only.\n",
  "learnings.md": "# Novium Learnings\n\nPatterns that worked / didn't. Append-only.\n",
};
for (const [name, content] of Object.entries(files)) {
  const p = join(memDir, name);
  if (!existsSync(p)) writeFileSync(p, content, "utf8");
}
console.log(`✅ memory store ready: ${join(TARGET, ".novium", "memory")}`);

console.log(`\n✅ install complete. Skills active: ${skills.join(", ")}`);
console.log(`  Run: ${PY} ${PY_ARGS.join(" ")} .skill/skill_harness.py --provider mock --cache -v   (validate)`);
console.log(`  Run: ${PY} ${PY_ARGS.join(" ")} .skill/skill_harness.py --sync --detect               (refresh mirrors)`);
