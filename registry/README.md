# Bundled offline registry

This directory is a tiny, self-contained NUPM registry so a source checkout can
`search`, `info` and `install` packages with **no network access**.

## What is bundled

| Package | Kind | Versions | Notes |
| --- | --- | --- | --- |
| `hello-novium` | `lang` | `1.0.0`, `1.1.0` | Two versions, exercises version selection (`^1.0.0` picks `1.1.0`). |
| `novium-std-math` | `lang` | `1.0.0` | Depends on `hello-novium@^1.0.0`, exercises transitive resolution. |
| `novium-sample-lib` | `cabi` | `0.2.0` | Header-only, exercises the C ABI handler / `.novium-cdeps.json`. |
| `novium-python-helpers` | `python` | `0.1.0` | Exercises the Python handler / `requirements.lock.txt`. |
| `novium_agent_skill` | `skill` | `1.1-b1` | Novium Agent Skill (operator skill + 11 specialists + A/B harness). `nupm install novium_agent_skill` copies it to `.novium/skills/` and activates `.skill/`, agent mirrors and `.novium/memory/` via the package's declared `ecosystem.nupm.install` step. Source mirrored from the sibling checkout by `scripts/sync_agent_skill.py`. |

Layout:

```
registry/
  registry.json                 # index NUPM reads
  pkgs/*.nupkg                  # real ZIP archives (plain text/JSON inside)
  packages/<name>/<version>/    # editable plain-text sources for those archives
  README.md                     # this file
```

`registry.json` follows NUPM's index schema:

```json
{
  "registry_version": "1.0",
  "packages": {
    "<name>": {
      "<version>": {
        "name": "...",
        "version": "...",
        "kind": "lang|cabi|python|...",
        "description": "...",
        "url": "file:///absolute/path/to/pkgs/<name>-<version>.nupkg",
        "sha256": "<sha256 of the .nupkg file>",
        "dependencies": {},
        "options": {}
      }
    }
  }
}
```

Archives are ZIP files with `.nupkg` extension; NUPM recognizes them as remote
artifacts by the extension and extracts them with its safe ZIP extractor.

## Pointing NUPM at it

From the **source checkout root**, pass the path to the index **file** (a bare
directory is not accepted — see "Known limitation" below):

```powershell
python novium-upm.py --registry registry/registry.json search
python novium-upm.py search --kind cabi --registry registry/registry.json
python novium-upm.py info --registry registry/registry.json hello-novium
```

Note the `info` form: the `--registry` flag must come **after** `info`, because
the `info` subparser defines its own `--registry` whose default shadows the
global one.

For an install you run from a **project directory**, pass a `file:///...`
URI pointing at `registry.json`. On Windows a bare absolute path such as
`C:\...\registry.json` is misparsed as a URL with scheme `c` — build the URI
with `[uri]`:

```powershell
$root = "C:\path\to\NUPM"
$regUri = ([uri](Join-Path $root "registry\registry.json")).AbsoluteUri
cd $env:TEMP
mkdir offline-demo; cd offline-demo
python "$root\novium-upm.py" init demo
python "$root\novium-upm.py" --registry $regUri install hello-novium
python "$root\novium-upm.py" --registry $regUri install novium-std-math
python "$root\novium-upm.py" --registry $regUri install novium-sample-lib
python "$root\novium-upm.py" --registry $regUri install novium-python-helpers
```

## Regenerating / extending

After editing any source under `packages/`, rebuild the archives and index:

```powershell
python scripts/gen_registry.py
```

To add a package: create `packages/<name>/<version>/novium.json` (plus any
text files), optionally add `registry-options.json` for handler options such as
`include` / `header_only` / `symbols`, then re-run the generator. Archiving is
deterministic (fixed member timestamps and ordering) so checksums stay stable;
only the absolute `file://` URLs in `registry.json` change when the checkout
moves. **Re-run the generator after moving or cloning the checkout** — the
index stores absolute archive URLs (see "Known limitation" below).

You can also publish a project you created with `nupm init` straight into this
registry with `python novium-upm.py --registry registry publish <project-dir>`;
that uses NUPM's own `publish_local` writer (which produces the same schema,
though with non-deterministic ZIP timestamps and a different archive layout).

## Known limitations (NUPM code, not fixable from this directory)

All four were reproduced on Windows with this bundled registry:

1. **`--registry` must name `registry.json`, not the directory.** Passing
   `--registry registry` from the checkout root prints
   `warning: registry 'registry' unavailable: [Errno 13] Permission denied: 'registry'`
   because `PackageRegistry.load_index()` calls `Path.read_bytes()` on the
   directory. Use `--registry registry/registry.json`.
2. **Global `--registry` is shadowed by the `info` subparser's own `--registry`.**
   `python novium-upm.py --registry <x> info <pkg>` reports "not found in cache
   or local project"; put the flag after `info` instead. (`reinstall`, `x` and
   `import` define their own `--registry` too.)
3. **Bare Windows absolute paths are not accepted as registry URLs.**
   `--registry C:\...\registry.json` fails with
   `Unsupported registry protocol: c` because `urllib.parse.urlparse()` reads
   the drive letter as a scheme. Use a `file:///C:/.../registry.json` URI.
4. **Archive URLs are not resolved relative to the index.** `load_index()`
   resolves a *relative index path* against the process CWD, but archive URLs
   from the index go straight to `downloader._local_path()` / `download()`,
   which also resolve against the CWD — not the registry directory. A relative
   archive URL such as `pkgs/hello-novium-1.0.0.nupkg` works only if the process
   runs from `registry/`. That is why this bundled index bakes absolute
   `file://` URLs and why `scripts/gen_registry.py` exists. A proper fix belongs
   in `nupm/registry.py` / `nupm/downloader.py`: resolve relative archive URLs
   against the index location.
