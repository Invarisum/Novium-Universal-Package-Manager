#!/usr/bin/env node
/**
 * Cross-platform test runner for the Novium Agent Skill.
 * Picks a working Python (py -3 / python3 / python; override with NOVIUM_PYTHON)
 * and runs self-test -> mock A/B gate -> router goldens -> repo integrity.
 */
import { spawnSync } from "node:child_process";
import { join, dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");

function pickPython() {
  const candidates = [];
  if (process.env.NOVIUM_PYTHON) candidates.push([process.env.NOVIUM_PYTHON, []]);
  if (process.platform === "win32") candidates.push(["py", ["-3"]], ["python", []], ["python3", []]);
  else candidates.push(["python3", []], ["python", []]);
  for (const [cmd, prefix] of candidates) {
    const r = spawnSync(cmd, [...prefix, "--version"], { encoding: "utf8" });
    if (r.status === 0) return { cmd, prefix };
  }
  return null;
}

const py = pickPython();
if (!py) {
  console.error("⛔ no Python 3 interpreter found (set NOVIUM_PYTHON)");
  process.exit(1);
}
console.log(`Python: ${py.cmd} ${py.prefix.join(" ")}`.trim());

const steps = [
  [".skill/skill_harness.py", "--self-test"],
  [".skill/skill_harness.py", "--provider", "mock", "--gate", "operator"],
  [".skill/bin/test-route-score.py"],
  ["bin/test-repo.py"],
];

for (const args of steps) {
  console.log(`\n$ ${py.cmd} ${[...py.prefix, ...args].join(" ")}`);
  const r = spawnSync(py.cmd, [...py.prefix, ...args], { cwd: ROOT, stdio: "inherit" });
  if (r.status !== 0) {
    console.error(`\n⛔ failed (exit ${r.status}): ${args.join(" ")}`);
    process.exit(r.status || 1);
  }
}
console.log("\n✅ all test suites green");
