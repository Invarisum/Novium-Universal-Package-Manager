# Windows Distribution & SmartScreen

NUPM ships a Windows installer (`nupm-setup.exe`) and standalone executables
(`nupm.exe`, `novium.exe`). Because PyInstaller bootloaders are heavily abused
by malware, unsigned PyInstaller EXEs are frequently flagged by Microsoft
Defender SmartScreen as **"unknown publisher"** or **"unknown code"**.

This document explains how to minimize SmartScreen warnings and how to release
NUPM for Windows without spending money on code-signing certificates.

> **v1.4 stable.** See [Known issues](KNOWN-ISSUES.md) for the honest
> before rolling this out widely.

---

## Install - the hero path (Windows)

**One-liner (recommended)** — paste into PowerShell:

```powershell
iwr -useb https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/install.ps1 | iex
```

This downloads the lean source bundle, provisions a private Python only if
needed (your existing Pythons are **never** removed), and puts `nupm` on
your user PATH. Afterwards:

1. **Close and reopen your terminal** (already-open terminals won't see the
   new PATH).
2. Run `nupm --version` and `nupm quickstart` to verify.

> ⚠️ `.ps1` files do not run when double-clicked — double-clicking opens
> Notepad. Use the one-liner above, right-click → **Run with PowerShell**,
> or `powershell -ExecutionPolicy Bypass -File install.ps1`.

### Advanced / optional: `nupm-setup.exe`

The self-contained setup EXE is unsigned, so SmartScreen will usually warn:

1. Click **More info** (small text at the bottom of the blue dialog).
2. Click **Run anyway**.
3. Or pre-empt it: right-click `nupm-setup.exe` → **Properties** → check
   **Unblock** → **OK**, then run it.

There's no way to eliminate this warning without a paid EV code-signing
certificate. The one-liner above avoids the EXE entirely.
(**Decision, 2026-12-15:** accept the warning until a signing certificate is provisioned;
enabled later by setting the `NOVIUM_CODESIGN_PFX`/`NOVIUM_CODESIGN_PASSWORD`
secrets — the release workflow then signs automatically. Azure Trusted
Signing is also wired into the release workflow: set repository variable
`NOVIUM_TRUSTED_SIGNING=true` plus the `NOVIUM_AZURE_CREDENTIALS`,
`NOVIUM_AZURE_ENDPOINT`, `NOVIUM_AZURE_ACCOUNT` and
`NOVIUM_AZURE_PROFILE` secrets and the workflow signs with
`signtool` + `Azure.CodeSigning.Dlib` automatically.)

Other methods, in order of preference:

| Method | Command / Action |
|--------|-----------------|
| **One-liner (best)** | `iwr -useb https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/install.ps1 \| iex` |
| **Run downloaded .ps1** | Right-click `install.ps1` → **Run with PowerShell** |
| **PowerShell terminal** | `powershell -ExecutionPolicy Bypass -File install.ps1` |
| **Double-click EXE (advanced)** | Download `nupm-setup.exe` and double-click it (SmartScreen steps above) |
| **Source zip + pip (advanced)** | Download `nupm-source.zip`, unzip, `pip install -e .` |
| **MSI (advanced)** | `nupm-1.4.0.msi` from the release page |

### Uninstall

- Script install: `.\install.ps1 -Uninstall`
- EXE install: `nupm-setup.exe --uninstall`

Both stop the background daemon, remove the install + bin dirs, strip the
PATH entry and shell-profile snippet, and remove the Add/Remove Programs
entry. **Older Python installations are never touched.**

---

## 1. Ship source-first, not EXE-first (recommended)

The single most effective way to avoid SmartScreen is to **not make a raw
unsigned EXE the primary download**.

Preferred flow:

1. Attach `nupm-source.zip` (lean source bundle) to the GitHub release.
2. Provide `scripts/install.ps1` (Windows) and `scripts/install.sh` (POSIX).
3. The installer downloads Python if needed, creates a venv, and runs
   `pip install -e .` or copies the source tree into `%LOCALAPPDATA%\Novium`.

PowerShell/Bash scripts trigger SmartScreen far less often than a bare
downloaded `.exe`, and when they do, the warning is usually just a generic
"Windows protected your PC" without the scary "unknown publisher"
code-signing language.

If you must ship an EXE, make it a **thin launcher** that downloads and runs
the real tool from `%LOCALAPPDATA%\Novium`, not a self-contained PyInstaller
blob that extracts and runs from `%TEMP%`.

---

## 2. Publish only on GitHub Releases

SmartScore/domain reputation matters. `github.com` is highly trusted. A
download from a personal website, Dropbox, or a random file host is flagged
much faster.

- Attach `nupm-setup.exe`, `nupm.exe`, `novium.exe`, and `nupm-source.zip` to
  a GitHub Release.
- Reference the release URL in your install scripts.
- Never hotlink binaries from random CDNs.

---

## 3. Never download-and-execute from `%TEMP%`

SmartScreen flags binaries that are downloaded to the temp folder and
immediately executed—a classic malware pattern.

**Do this instead:**

- Download to `%LOCALAPPDATA%\Novium\downloads\`
- Verify SHA-256 against `SHA256SUMS` (hosted on the same GitHub release)
- Extract/install to `%LOCALAPPDATA%\Novium\`
- Launch from there

This separates the "download" trust boundary from the "execute" trust
boundary.

---

## 4. Do not pack or obfuscate the EXE

PyInstaller already bundles and compresses your code. Adding UPX, PyArmor, or
any extra packer makes SmartScreen much more likely to flag it.

- Ship the plain PyInstaller output.
- Do not encrypt or virtualize the code.
- Do not embed downloaded payloads inside the EXE.

---

## 5. Embed a real `VERSIONINFO` resource

A nameless EXE looks suspicious. Give it identity so Windows and SmartScreen
can attribute it:

```
VS_VERSION_INFO VERSIONINFO
FILEVERSION 1,4,0,16
PRODUCTVERSION 1,4,0,16
FILEFLAGSMASK 0x3fL
FILEFLAGS 0x0L
FILEOS 0x40004L
FILETYPE 0x1L
FILESUBTYPE 0x0L
BEGIN
    BLOCK "StringFileInfo"
    BEGIN
        BLOCK "040904E4"
        BEGIN
            VALUE "CompanyName", "Novium\0"
            VALUE "FileDescription", "Novium Universal Package Manager\0"
            VALUE "FileVersion", "1.4.0.16\0"
            VALUE "InternalName", "nupm\0"
            VALUE "LegalCopyright", "Copyright © Invarisum-Novium systems division\0"
            VALUE "OriginalFilename", "nupm.exe\0"
            VALUE "ProductName", "Novium Universal Package Manager\0"
            VALUE "ProductVersion", "1.4.0.16\0"
        END
    END
    BLOCK "VarFileInfo"
    BEGIN
        VALUE "Translation", 0x409, 1252
    END
END
```

PyInstaller: `pyinstaller --version-file=version.rc --name nupm nupm.py`

Without this, SmartScreen sees a binary with no publisher, no product name, no
version—easy to flag.

---

## 6. Request the correct execution level

In your version resource or PyInstaller manifest, include:

```xml
<requestedExecutionLevel level="asInvoker" uiAccess="false"/>
```

or `highestAvailable` if you truly need admin. Don't ask for admin unless the
installer actually needs it (e.g., writing to `C:\Program Files`). An unsigned
EXE asking for admin is an instant SmartScreen escalation.

---

## 7. Attach `SHA256SUMS` to every release

```
nupm-setup.exe   <sha256>
novium.exe       <sha256>
```

Tell users to verify:

```powershell
Get-FileHash nupm-setup.exe -Algorithm SHA256
```

This doesn't stop SmartScreen, but it gives you a response when users ask
"is this file safe?" and it makes your release look professional.

---

## 8. If a user gets blocked, give them the exact unblock steps

SmartScreen on an unsigned EXE usually shows:

> Windows protected your PC  
> Microsoft Defender SmartScreen prevented an unrecognized app from starting.  
> **More info** → **Run anyway**

Tell users:

1. Click **More info** (small text at the bottom).
2. Click **Run anyway**.
3. Or, before running: right-click `nupm-setup.exe` → **Properties** → check
   **Unblock** → **OK** (removes the Mark-of-the-Web zone identifier).

---

## 9. Submit false positives (temporary relief only)

If a specific build gets flagged:

- Submit it to Microsoft: https://www.microsoft.com/en-us/wdsi/filesubmission  
  Select "Clean file / False positive."
- Include the GitHub release URL.

This clears **that exact file hash**. It does **not** clear the next build.
Use it for critical releases, but don't rely on it.

---

## 10. What does NOT work

| Myth | Reality |
|------|---------|
| Self-signed code signing cert | SmartScreen still shows "unknown publisher" because it's not in the trusted root. |
| Free code signing certs | Let's Encrypt does not issue code-signing certificates. |
| Adding folder exclusions yourself | You can't force users to do this; it's a user-side setting. |
| Renaming `.exe` to `.com` or `.scr` | Makes it look *more* like malware. |
| Packing with UPX | Makes SmartScreen *more* aggressive. |

---

## Realistic expectation

Without a paid EV code-signing certificate, **you cannot guarantee zero
SmartScreen blocks** for a downloaded Windows EXE. The goal is to make the
block rare and the bypass trivial (one extra click).

The architecture that avoids it entirely is: **source-first distribution with
script installers, and the EXE as an optional convenience download.**

---

## Release checklist

- [ ] GitHub Release created
- [ ] `nupm-source.zip` attached (primary download)
- [ ] `nupm-setup.exe` attached (optional, signed if possible)
- [ ] `SHA256SUMS` attached
- [ ] `install.ps1` and `install.sh` committed to `scripts/`
- [x] `VERSIONINFO` embedded in every PyInstaller build (generated per-exe
      by `scripts/build_windows_installer.py` in PyInstaller's text format)
- [ ] Installer writes to `%LOCALAPPDATA%\Novium`, not `%TEMP%`
- [ ] Users instructed to click "More info → Run anyway" if blocked
