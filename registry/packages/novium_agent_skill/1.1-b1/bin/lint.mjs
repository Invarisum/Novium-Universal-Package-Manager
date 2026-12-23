#!/usr/bin/env node
/**
 * Static checks for the Novium Agent Skill package (no network, no writes).
 * Validates manifests, specialist skill layout, mirrors and NUPM task wiring.
 */
import { readFileSync, existsSync, readdirSync, statSync } from "node:fs";
import { join, dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
let failed = 0;
function check(name, ok, detail = "") {
  console.log(`  ${ok ? "OK  " : "FAIL"} ${name}${detail ? ` - ${detail}` : ""}`);
  if (!ok) failed++;
}

function readJson(rel) {
  const p = join(ROOT, rel);
  try {
    return JSON.parse(readFileSync(p, "utf8"));
  } catch (e) {
    check(`${rel} is valid JSON`, false, String(e.message || e).slice(0, 100));
    return null;
  }
}

console.log("[manifests]");
const novium = readJson("novium.json");
const pkg = readJson("package.json");
const agentMap = readJson(".skill/agent-map.json");
const plugin = readJson(".claude-plugin/plugin.json");
const market = readJson(".claude-plugin/marketplace.json");
for (const [rel, val] of [["novium.json", novium], ["package.json", pkg],
  [".skill/agent-map.json", agentMap], [".claude-plugin/plugin.json", plugin],
  [".claude-plugin/marketplace.json", market]]) {
  check(`${rel} is valid JSON`, Boolean(val));
}

if (novium) {
  check("novium.json kind is skill", novium.kind === "skill", String(novium.kind));
  check("version matches package.json", pkg && novium.version === pkg.version,
    `${novium.version} vs ${pkg && pkg.version}`);
  const nupmTasks = ((novium.ecosystem || {}).nupm) || {};
  for (const key of ["build", "test", "lint"]) {
    check(`ecosystem.nupm.${key} declared`, typeof nupmTasks[key] === "string" && nupmTasks[key].trim().length > 0);
  }
  check("ecosystem.nupm.install activation declared",
    Array.isArray(nupmTasks.install) && nupmTasks.install.includes("{project}"));
}

console.log("[specialists: Agent Skills spec]");
const skillsDir = join(ROOT, ".skill", "skills");
const folders = existsSync(skillsDir)
  ? readdirSync(skillsDir).filter((n) => statSync(join(skillsDir, n)).isDirectory()).sort()
  : [];
const declared = novium ? [...(novium.ecosystem?.skills?.specialists || [])].sort() : [];
check("11 specialist folders", folders.length === 11, String(folders.length));
check("folders == novium.json specialists", JSON.stringify(folders) === JSON.stringify(declared));
for (const name of folders) {
  const p = join(skillsDir, name, "SKILL.md");
  // Normalize CRLF so the frontmatter parser is checkout-line-ending agnostic.
  const text = (existsSync(p) ? readFileSync(p, "utf8") : "").replace(/\r\n?/g, "\n");
  const m = text.match(/^---\n([\s\S]*?)\n---\n/);
  const fm = {};
  if (m) for (const line of m[1].split("\n")) {
    const i = line.indexOf(":");
    if (i > 0) fm[line.slice(0, i).trim()] = line.slice(i + 1).trim();
  }
  check(`${name}: frontmatter name matches folder`, fm.name === name, fm.name || "<none>");
  check(`${name}: description present`, Boolean(fm.description) && fm.description.length <= 1024);
}

console.log("[mirrors: up to date]");
const pyCandidates = [];
if (process.env.NOVIUM_PYTHON) pyCandidates.push([process.env.NOVIUM_PYTHON, []]);
if (process.platform === "win32") pyCandidates.push(["py", ["-3"]], ["python", []], ["python3", []]);
else pyCandidates.push(["python3", []], ["python", []]);
const py = pyCandidates.find(([cmd, prefix]) =>
  spawnSync(cmd, [...prefix, "--version"]).status === 0);
if (!py) {
  console.log("  - no Python found, skipping mirror freshness");
} else {
  const r = spawnSync(py[0], [...py[1], ".skill/skill_harness.py", "--sync", "--check"],
    { cwd: ROOT, encoding: "utf8" });
  const out = ((r.stdout || "") + (r.stderr || "")).trim();
  check("mirrors up to date", r.status === 0, out.split("\n").pop() || `exit ${r.status}`);
}

if (failed) {
  console.error(`\nFAIL ${failed} lint failure(s)`);
  process.exit(1);
}
console.log("\nOK lint green");
