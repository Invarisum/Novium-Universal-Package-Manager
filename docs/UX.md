# Calm CLI experience (v1.2, themed in v1.4)

NUPM is designed to be quiet by default, obvious when something is wrong, and
never to block waiting for input.

> *(calm CLI = it doesn't scream at you, unlike your compiler)*

## Terminal theme (v1.4)

Interactive output uses a compact, agentic-CLI style: a coral `✻` welcome
banner, box-drawing panels, `✓ / ✗ / ⚠ / ●` status glyphs, dim secondary text
and a braille activity spinner. It is entirely stdlib-only and degrades safely:

- `NO_COLOR`, `--json`, `--quiet`, redirected output and non-TTY consoles get
  plain, unstyled text with ASCII glyphs (`*`, `v`, `x`, `+`, `-`).
- On Windows, an interactive console is automatically switched to UTF-8 so the
  full glyph set is available; legacy code pages keep the ASCII fallback.

The theme lives in `nupm/theme.py` and is shared by `--help`, error messages,
`nupm setup`, `nupm doctor` and `nupm quickstart`.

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
standalone `novium`) inherits them. See `docs/error_codes.md` for the exit-code
and JSON contract.

## Sharing files on the local network

`nupm share` is a tiny stdlib HTTP peer (loopback by default — nothing leaves
your machine unless you bind to a LAN address):

```bash
nupm share serve --dir ./dist --host 0.0.0.0 --port 8901 --token secret --allow-upload
nupm share list 192.168.1.20:8901 --token secret
nupm share pull 192.168.1.20:8901 model.gguf -o ./models --sha256 <digest>
nupm share push 192.168.1.20:8901 ./my-file.bin --token secret
```

Names are validated against traversal/symlink escapes, the token is compared in
constant time, uploads are size-capped, and transfers are atomic. Leave
`--host` at `127.0.0.1` for purely local sharing.

`nupm cache share` bundles the locked packages from the current project into a
single `.tar.gz` you can hand to a colleague; they restore it with
`nupm cache import <archive>`.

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

Typos are highlighted instead of dumping a plain-text usage screen. For
example, `nupm instl` prints:

```
nupm: error: unknown command 'instl'
Did you mean 'install'?
Try: nupm install
```

The offending token is coloured (bold red) when the terminal supports it;
`NO_COLOR`, `--json`, `--quiet` and non-TTY output all fall back to plain text.
The same treatment covers unknown flags, invalid choices, missing arguments and
bad value types.

Unknown commands are intentionally terse — one error line plus one compact
suggestion line:

```
✗ nupm: error: unknown command 'instl'
   Did you mean 'install'?   Try: nupm install
```

In a real terminal it also offers `? Run 'nupm install' instead? [Y/n]:` —
press Enter (or `y`) and NUPM dispatches the corrected command for you. `n`
keeps the original exit code. Scripts, agents and non-TTY runs never see the
prompt.

A dim one-line joke lands under errors and typos in interactive sessions
(`'instl' would be a great command if commands were made of typos. 'install' is
 the real one.`). Set `NOVIUM_TROLL=0` to turn jokes off everywhere, or
`NOVIUM_TROLL=1` to force them on (even in scripts). Jokes never appear with
`--json`, `--quiet`, `--non-interactive`, `NOVIUM_AGENT`, or in non-TTY output.

Every human-facing failure ends with one actionable line:

```
Try: nupm doctor, then nupm repair
```

- `--verbose` adds a traceback.
- `--explain` adds security policy and recent audit context.
- Recovery tools are first-class: `setup`, `doctor`, `fix`, `repair`, `rollback`.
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
