# Calm CLI experience (v1.1)

NUPM is designed to be quiet by default, obvious when something is wrong, and
never to block waiting for input.

## Everyday commands

`nupm --help` shows only the common commands. Everything else is one step away:

```bash
nupm help all          # full command reference
nupm quickstart        # friendly first-run check
nupm explain           # policy, audit history, tool recommendations
```

## Quiet, machine-friendly, predictable

```bash
nupm --quiet b                       # no chatter
nupm --json search zlib              # machine-readable
nupm --yes repair                    # accept prompts
nupm --non-interactive ci            # never prompt; decline safely
NOVIUM_AGENT=1 nupm doctor           # preset: quiet + json + non-interactive
```

These flags are scoped to one command; nested dispatch (the family CLI and
standalone `novium`) inherits them. See `docs/JSON_SCHEMA.md` for the exit-code
and JSON contract.

## More small helpers

```bash
nupm fetch --from urls.txt -o downloads   # url [dest] [sha256] per line
nupm i --estimate                          # sizes + rough time, no changes
nupm cache du --top 5                      # disk usage and reclaimable bytes
nupm doctor --fix                          # check + safe fixes in one command
nupm shell prompt                          # compact status for your prompt
nupm outdated --digest                     # grouped upgrades with exact commands
```

`fetch` downloads multiple files concurrently with per-file ETA and verifies
each file's checksum when provided in the manifest. `--estimate` never modifies
anything. `doctor --fix` only applies safe, non-destructive repairs.

## Timing feedback

Installs and builds end with one calm summary line, e.g.:

```
nupm: installed 1 package(s) in 0.2s -> /path/to/project
nupm b: build finished in 1.4s
```

Large downloads show throttled progress with a real ETA derived from the
current transfer rate and `Content-Length`:

```
  novium-std-math: 42.3% (1.2MB/3.0MB, ~2.1s left)
```

Progress is suppressed for files under 1 MiB and under `--quiet`/`--json`, so
small/offline installs stay silent.

## When something goes wrong

Every human-facing failure ends with one actionable line:

```
Try: nupm doctor, then nupm repair
```

- `--verbose` adds a traceback.
- `--explain` adds security policy and recent audit context.
- Recovery tools are first-class: `doctor`, `fix`, `repair`, `rollback`.
- The hardening gate says "Needs attention before shipping" and points at
  `nupm fix` instead of just shouting "CRITICAL".

Prompts never hang: in a non-TTY context NUPM declines safely and prints the
exact `--yes` form to re-run. Nothing installs or upgrades external tools
without an explicit command.

## Self-update is quiet

Build/run no longer print update notices. `nupm self-update --check` (or
`nupm self-update`) is the only place that talks about versions, and verified
artifact updates are not claimed — reinstalling the local checkout requires
`NOVIUM_SELF_UPDATE_LOCAL=1`.
