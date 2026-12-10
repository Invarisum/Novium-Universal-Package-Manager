# Security Policy

## Supported versions

| Version | Supported          |
| ------- | ------------------ |
| 1.1.x   | :white_check_mark: |
| 1.0.x   | :x:                |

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

## Verifying a download

```powershell
python novium-upm.py h --path .          # hardening gate (exits non-zero on findings)
python novium-upm.py lock verify         # contentHash + checksum coherence
python novium-upm.py install --require-signature   # refuse unsigned registries
```
