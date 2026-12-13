# Security Policy

## Supported versions

| Version      | Supported          |
| ------------ | ------------------ |
| 1.4.x (beta) | :white_check_mark: |
| 1.3.x        | best effort        |
| <= 1.2.x     | :x:                |

## Reporting a vulnerability

Please **do not** open a public issue for security problems. Instead, email
`molordavaa.1@gmail.com` with:

- a description of the issue and its impact,
- a minimal reproduction (manifest/lockfile/registry inputs where relevant),
- the affected version (`nupm --version` / `python -c "import nupm; print(nupm.__version__)"`),
- any suggested remediation.

We aim to acknowledge reports within 3 business days and to provide a
remediation plan within 5-9 business days. Vulnerability closure might take more than 10 business days depending on criticality level. Please give us a reasonable window to
ship a fix before public disclosure and announcement. 

## Threat model & existing mitigations

NUPM treats **manifests, lockfiles, registry indexes, archives and
manifest-declared commands as untrusted input**. The relevant defenses:

- **Archive extraction**: ZipSlip / path-traversal rejection, symlink and
  device-file rejection, in-memory validation during decompression
  (`nupm/security.py`).
- **Integrity**: mandatory `sha256` on every download and lockfile entry;
  atomic, advisory-locked cache and registry writes (`nupm/locking.py`).
- **Supply chain**: optional Ed25519 signed indexes/packages with a TOFU trust
  store; `--require-signature` **fails closed** (`RegistrySignatureError` is
  never degraded), and a publisher key change is refused
  (`nupm/signing.py`).
- **Command execution**: declared commands reject NUL bytes / newlines /
  overlength payloads, run under a wall-clock timeout, and forwarded runtime
  args are quoted per-OS (`nupm/smart.py`).
- **Network**: size-bounded downloads and retry/backoff; registry scheme
  allow-list (`nupm/registry.py`, `nupm/harden.py`).

## Network access & telemetry

NUPM has **no telemetry**: no analytics, no crash reporting, no phone-home.
Outbound network happens only when you explicitly run a command that needs
it — `index` cache refresh, `fetch`/`download`, installs from URLs,
`self-update`, `share`, `serve` on your LAN, and the `setup` tool scan you
approve. `doctor`, `harden`, `audit`, `verify`, `list` and all local
project commands work fully offline. TLS verification is never disabled
implicitly in the downloaders: `NOVIUM_INSECURE_DOWNLOAD=1` is an explicit
opt-in that warns on stderr. The Windows setup installer additionally
retries without verification (with a loud warning) on machines whose CA
bundle cannot verify — downloads stay SHA-256-checked wherever a hash is
pinned.

## Dependency licenses

Runtime dependencies: **none required** (Python 3.10+ standard library).
Bundled in the Windows executables: cryptography (Apache-2.0 OR
BSD-3-Clause), PyYAML (MIT), setuptools (MIT) — see [NOTICE](NOTICE) for
the full inventory. No GPL- or LGPL-licensed code is included.

## Verifying a download

```powershell
python novium-upm.py h --path .          # hardening gate (exits non-zero on findings)
python novium-upm.py lock verify         # contentHash + checksum coherence
python novium-upm.py install --require-signature   # refuse unsigned registries
```
