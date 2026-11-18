# Machine-readable output & exit codes (v1.1)

NUPM is scriptable. Use `--json` on supported commands (or the global
`--json` flag as a convenience) and check the exit code.

## Exit codes (stable contract)

| Code | Meaning | Typical cause |
|---|---|---|
| `0` | success | command completed |
| `1` | problem | missing manifest, failed resolution, failed integrity check, failed command |
| `2` | usage / invalid input | unknown command, bad argument, missing required option |
| `130` | interrupted | Ctrl-C |

Human failures always print one actionable `Try: <command>` line when not
quiet. Use `--verbose` (or `NOVIUM_VERBOSE=1`) for a traceback, `--explain`
for security/policy context, and `--quiet` to suppress all non-essential output.

## Global flags

| Flag | Environment | Effect |
|---|---|---|
| `--quiet` | `NOVIUM_QUIET=1` | essential output only |
| `--json` | `NOVIUM_JSON=1` | machine-readable output where supported |
| `--yes`, `-y` | `NOVIUM_YES=1` | accept confirmation prompts |
| `--non-interactive` | `NOVIUM_NON_INTERACTIVE=1` | never prompt; decline safely |
| `--verbose` | `NOVIUM_VERBOSE=1` | include tracebacks and context |
| `--explain` | `NOVIUM_EXPLAIN=1` | include policy/audit context |
| — | `NOVIUM_AGENT=1` | preset: quiet + json + non-interactive |

All flags are scoped to the outermost command; nested dispatch (family CLI,
runner) inherits them without leaking into the next invocation.

## Output shapes

JSON is pretty-printed and key-sorted. Shapes are grouped by command family:

### Discovery / metadata
- `search --json` → `{"query": str, "results": [{"name", "kind", "description", "latest", "versions": [...]}]}`
- `info --json` → `{"name", "versions": [...], "latest", ...}`
- `list --json` → `{"count": int, "packages": [{"kind", "name", "version", "source", "profile"}]}`
- `outdated --json` → `{"rows": [{"name", "current", "latest"}]}`

### Safety / diagnostics
- `audit --json` → `{"problems": [str], "vulnerabilities": [...]}`
- `ci --json` → `{"ok": bool, "stages": [{"name", "status", ...}]}`
- `prune --json`, `sbom --diff --json`, `licenses --json` → family-specific objects with `ok`/`items`
- `explain --json` → `{"audit": {"ok", "detail", "path"}, "policy": {...}, "recommendations": {...}}`

### Software / toolchain / shell
- `software list --json` → `{"global_ledger", "project_ledger", "tools": {...}, "packages": {...}, "projects": {...}}`
- `software scan --json` → `{"global_ledger", "project_ledger", "tools": [str], "projects": [str]}`
- `software recommend --json` / `toolchain recommend --json` → `{"ok", "detected": {name: version}, "missing": [{name, reason, kind, backend, hint}], "upgrades": [{kind, name, ...hint}]}`
- `toolchain detect --json` → `{tool: {"name", "exe", "path", "version", "kind", "backend", "detected_at"}}`

### Install / fetch
- `install --json`, `add --json`, `update --json` → `{"updated": [...], "skipped": [...], "errors": [...]}`
- `fetch --json` → `{"downloads": [{"url", "path", "bytes", "sha256"}]}`

Commands without `--json` emit plain text intended for humans; build/run/test
print their child process output verbatim so exit codes and streams pass through.

## Agent recipe

```bash
NOVIUM_AGENT=1 nupm quickstart            # one-shot, no prompts, quiet
nupm --json --non-interactive search foo  # parse stdout
nupm --json --explain doctor              # findings + policy context
nupm --quiet --yes repair                 # apply safe repairs without prompts
```

If a command would prompt in a non-TTY context, NUPM declines safely and prints
the exact `--yes` form to re-run — it never blocks waiting for input.
