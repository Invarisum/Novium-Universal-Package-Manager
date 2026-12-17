"""Structured codes for the NUPM CLI: errors *and* success/info notices.

Every surfaced code has the form ``X-XX``:

* the first digit (``X``) is the category — ``0`` success/informational,
  ``1`` nupm core, ``2`` install, ``3`` network, ``4`` build/test,
  ``5`` everything else;
* ``-`` is the fixed separator (the ``z`` in the ``XzXX`` pattern);
* the trailing two digits (``XX``) identify the specific case.

Error blocks print the code, a one-line inspection of what is wrong, a
**fix route** (the small canonical recovery that always works), and a link
to this repository's ``docs/error_codes.md`` entry. Success codes appear on
noteworthy non-failure outcomes the same way.
"""
from __future__ import annotations

import re
from typing import Any

#: Base URL of the human-readable code catalog in this repository.
DOCS_BASE = (
    "https://github.com/Invarisum/Novium-Universal-Package-Manager"
    "/blob/main/docs/error_codes.md"
)

#: Category digit -> human label. ``0`` is success/informational.
CATEGORIES: dict[int, str] = {
    0: "success / informational (not a failure)",
    1: "nupm core (manifest, lockfile, config, cache, CLI)",
    2: "install (resolve, fetch, verify, handlers, winget)",
    3: "network (DNS, TLS, HTTP, registry endpoints)",
    4: "build/test (tasks, toolchains, compile, suites)",
    5: "other (permissions, input, platform, limits)",
}

_CODE_RE = re.compile(r"^([0-5])-\d{2}$")

# code -> (title, inspection line, fix route). The fix route is the small
# canonical recovery that always works — usually one command. Titles render
# in the CLI block; docs/error_codes.md carries the same codes as ``## X-XX``
# headings.
ERRORS: dict[str, tuple[str, str, str]] = {
    # -- 0: success / informational ----------------------------------------
    "0-01": ("completed — nothing to do",
             "the requested state already holds",
             "nupm status"),
    "0-02": ("served from local cache",
             "no network was used; artifacts came from the local cache",
             "nupm i   (later, without --offline, to refresh)"),
    "0-03": ("completed with graceful skips",
             "transient failures were skipped; re-run to retry skipped units",
             "nupm i   (re-run retries the skipped units)"),
    "0-04": ("already up to date",
             "everything matches the newest compatible versions",
             "nupm outdated   (to see what lies beyond your constraints)"),
    "0-05": ("dry-run plan only — no changes made",
             "this was a preview; re-run without --dry-run to apply",
             "nupm i   (re-run without --dry-run to apply the plan)"),
    # -- 1: nupm core -----------------------------------------------------
    "1-01": ("manifest not found",
             "no novium.json in this directory",
             "nupm init"),
    "1-02": ("manifest validation failed",
             "novium.json does not satisfy the manifest schema",
             "nupm manifest   (prints the offending field)"),
    "1-03": ("lockfile missing",
             "no novium.lock.json in this project",
             "nupm install"),
    "1-04": ("lockfile integrity failed",
             "content hash or package checksums no longer match the lockfile",
             "nupm i --reinstall   (rebuilds everything from the lockfile)"),
    "1-05": ("lockfile drift",
             "novium.lock.json is out of date with novium.json",
             "nupm install   (re-syncs and rewrites the lockfile)"),
    "1-06": ("config invalid",
             "a nupm.conf file (or NOVIUM_CONFIG) failed to parse",
             "nupm config list   (shows the active file and candidates)"),
    "1-07": ("unknown config key",
             "the configuration key is not part of the NUPM schema",
             "nupm config list   (lists every valid key)"),
    "1-08": ("usage error",
             "arguments do not match the command's expected usage",
             "nupm help all"),
    "1-09": ("unknown command",
             "the subcommand does not exist",
             "nupm help all"),
    "1-10": ("project store corrupt",
             "the .novium directory has missing/corrupt metadata",
             "nupm clean   (then `nupm install` to rebuild)"),
    "1-11": ("cache metadata corrupt",
             "the global cache entry lacks a readable .novium-package.json",
             "nupm cache clean   (then `nupm i --reinstall`)"),
    "1-12": ("unsupported package kind",
             "the package kind is not one of the 8 manifest domains",
             "nupm help all   (lists the valid kinds)"),
    "1-13": ("manifest version unsupported",
             "novium.json uses an edition this NUPM cannot read",
             "nupm self-update"),
    "1-14": ("environment broken",
             "the materialized .novium env is missing activation scripts",
             "nupm fix --yes"),
    "1-15": ("daemon unavailable",
             "the persistent fast-command server is not running or is stale",
             "nupm daemon start"),
    "1-16": ("workspace member missing",
             "a workspace member directory does not exist",
             "nupm workspace status"),
    "1-17": ("background job failure",
             "a queued background job ended in an error state",
             "nupm job list"),
    # -- 2: install --------------------------------------------------------
    "2-01": ("resolution failed",
             "the dependency solver could not satisfy the requirements",
             "nupm why-not <pkg>@<ver>   (shows the blocking constraint)"),
    "2-02": ("package not found",
             "no registry entry matches this package name",
             "nupm search <name>   (finds the correct package id)"),
    "2-03": ("version conflict",
             "requested versions conflict across dependencies",
             "nupm why-not <pkg>@<ver>"),
    "2-04": ("checksum mismatch",
             "downloaded artifact hash does not match the recorded SHA-256",
             "nupm i --reinstall <pkg>   (re-downloads and re-verifies)"),
    "2-05": ("offline cache miss",
             "--offline was set but the artifact is not in the local cache",
             "nupm i   (re-run without --offline to fetch)"),
    "2-06": ("backend delegate failed",
             "the external package manager (pip/cargo/go/apt) reported an error",
             "nupm i --via <backend> <pkg>   (re-run to see the backend error)"),
    "2-07": ("handler failed",
             "the package-kind handler crashed during install/post-install",
             "nupm i --reinstall <pkg>"),
    "2-08": ("package metadata invalid",
             "the registry entry is missing required fields (url/sha256/kind)",
             "nupm info <pkg>   (shows what the registry returned)"),
    "2-09": ("registry signature untrusted",
             "the registry index is unsigned or fails signature verification",
             "nupm trust list   (then pin the publisher with `nupm trust add`)"),
    "2-10": ("publisher key mismatch",
             "the index signature does not match the pinned publisher key",
             "nupm trust list"),
    "2-11": ("winget install failed",
             "the winget CLI returned a non-success exit code",
             "nupm i --via winget <id>   (re-run to see the winget error)"),
    "2-12": ("external tool install failed",
             "installing directly from a vendor URL failed",
             "nupm i --from-page <url> --list   (verify the artifact list)"),
    "2-13": ("download page unreadable",
             "no downloadable artifacts were found on --from-page",
             "nupm i --from-page <url> --list"),
    "2-14": ("unsafe artifact path",
             "the archive contains absolute paths or .. traversal (ZipSlip)",
             "nupm fetch <url>   (download manually to inspect the archive)"),
    "2-15": ("post-install failed",
             "a post-install hook (env materialization, shims) failed",
             "nupm fix --yes"),
    "2-16": ("uninstall failed",
             "the package store/lockfile could not be updated",
             "nupm uninstall <pkg>   (re-run; check file locks)"),
    "2-17": ("runtime toolchain failed",
             "installing a Novium runtime toolchain failed",
             "nupm runtime list   (check installed runtimes)"),
    "2-18": ("local source missing",
             "an editable/local-path dependency does not exist on disk",
             "nupm manifest   (shows the offending path)"),
    "2-19": ("install interrupted",
             "a previous install left partial state",
             "nupm repair --yes"),
    "2-20": ("insufficient space",
             "not enough free disk space for the download/extract",
             "nupm cache gc"),
    # -- 3: network ----------------------------------------------------------
    "3-01": ("network unreachable",
             "DNS resolution or the TCP connection to the host failed",
             "nupm doctor"),
    "3-02": ("TLS failure",
             "the TLS handshake or certificate chain failed verification",
             "nupm i --insecure <pkg>   (escape hatch; fix the store after)"),
    "3-03": ("HTTP error",
             "the remote server answered with an HTTP error status",
             "nupm i   (re-run; transient server errors clear themselves)"),
    "3-04": ("timeout",
             "the remote did not respond within the configured timeout",
             "nupm i   (re-run; downloads resume where they stopped)"),
    "3-05": ("registry unreachable",
             "the configured registry endpoint could not be reached",
             "nupm doctor"),
    "3-06": ("registry index malformed",
             "registry.json is not valid JSON or has an unexpected shape",
             "nupm doctor"),
    "3-07": ("signature material missing",
             "the signed index has no signature block to verify",
             "nupm trust list"),
    "3-08": ("proxy misconfigured",
             "the configured proxy refused or failed the request",
             "nupm config list   (check proxy settings)"),
    "3-09": ("rate limited",
             "the remote answered 429; wait and retry",
             "nupm i   (retry after a minute)"),
    "3-10": ("transfer corrupted",
             "the byte stream ended early or failed mid-transfer",
             "nupm fetch <url>   (resumable re-download)"),
    # -- 4: build/test -------------------------------------------------------
    "4-01": ("build task failed",
             "the build command exited non-zero",
             "nupm b   (re-run to see the full compiler/build output)"),
    "4-02": ("test task failed",
             "the test command exited non-zero",
             "nupm t   (re-run to see the failing suite)"),
    "4-03": ("lint task failed",
             "the lint command exited non-zero",
             "nupm lint"),
    "4-04": ("build tool missing",
             "the build tool (cmake/cargo/go/...) is not on PATH",
             "nupm setup --yes"),
    "4-05": ("no build task found",
             "no declared or auto-detected build/run/test task",
             "nupm quickstart   (shows what was detected)"),
    "4-06": ("build system error",
             "the build system failed during configure/generate",
             "nupm b   (re-run after fixing the build files)"),
    "4-07": ("compile/link failure",
             "the compiler or linker reported errors",
             "nupm b"),
    "4-08": ("test framework missing",
             "the declared test runner is not installed",
             "nupm t   (prints the missing runner)"),
    "4-09": ("stress framework missing",
             "Novium Test framework/universal_stress was not found",
             "nupm stress   (prints the expected location)"),
    "4-10": ("artifact missing",
             "the expected build output was not produced",
             "nupm b"),
    "4-11": ("toolchain too old",
             "the toolchain version is below the required minimum",
             "nupm setup --yes"),
    "4-12": ("unknown build target/profile",
             "the --target/--profile does not match a known build configuration",
             "nupm toolchain recommend"),
    # -- 5: other ------------------------------------------------------------
    "5-01": ("permission denied",
             "the filesystem or OS refused the operation",
             "re-run the command elevated (sudo / Run as administrator)"),
    "5-02": ("file locked",
             "another process holds a lock on the file",
             "close the other program, then re-run the command"),
    "5-03": ("disk full",
             "the filesystem reported no space left",
             "nupm cache gc"),
    "5-04": ("interrupted",
             "the operation was cancelled by the user (Ctrl-C)",
             "re-run the command"),
    "5-05": ("internal error",
             "an unexpected NUPM bug",
             "re-run with --verbose and report at "
             "github.com/Invarisum/Novium-Universal-Package-Manager/issues"),
    "5-06": ("platform unsupported",
             "this feature is not implemented on the current OS",
             "nupm doctor   (or use WSL / a supported OS)"),
    "5-07": ("optional dependency missing",
             "an optional extra is not installed",
             "pip install 'novium-upm[signing]'"),
    "5-08": ("invalid input",
             "a URL, path or package spec is malformed",
             "nupm help all   (check the exact argument shape)"),
    "5-09": ("resource limit exceeded",
             "a size/length/time limit configured for safety was hit",
             "nupm config list   (find and raise the relevant limit)"),
    "5-10": ("disabled by policy",
             "config or trust policy disables this operation",
             "nupm config list   (and `nupm trust list`)"),
}


class CodedError(Exception):
    """An error that carries an ``X-XX`` code for the CLI to surface."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or ERRORS.get(code, ("", "", ""))[0])
        self.code = code
        self.detail = detail


def fail(code: str, detail: str = "") -> CodedError:
    """Build (and typically raise) a :class:`CodedError` for ``code``."""
    return CodedError(code, detail)


def is_valid(code: str) -> bool:
    """True when ``code`` matches the ``X-XX`` shape and is cataloged."""
    return bool(_CODE_RE.match(code or "")) and code in ERRORS


def anchor(code: str) -> str:
    """GitHub anchor of the code's heading in docs/error_codes.md."""
    return code


def doc_link(code: str) -> str:
    """Deep link to the code's entry in the repository code catalog."""
    return f"{DOCS_BASE}#{anchor(code)}"


def format_error(code: str, detail: str = "") -> str:
    """Render the block shown whenever a coded error/success appears."""
    title, inspection, fix = ERRORS.get(
        code, ("unknown code",
               "this code is not in the catalog; "
               "see the full list at the link below",
               "nupm code --list"))
    lines = [
        f"code {code}: {title}",
        f"  inspection: {inspection}",
        f"  fix route:  {fix}",
        f"  reference:  {doc_link(code)}",
    ]
    if detail:
        lines.insert(1, f"  detail:     {detail}")
    return "\n".join(lines)


#: exception class -> code. Declared after ERRORS so callers can extend it.
EXCEPTION_CODES: dict[type[BaseException], str] = {}


def register_exception(exc_type: type[BaseException], code: str) -> None:
    """Attach ``code`` to ``exc_type`` (used by cli's central handler)."""
    EXCEPTION_CODES[exc_type] = code


def describe(code: str) -> dict[str, Any]:
    """Machine-readable description (used by tests and tooling)."""
    title, inspection, fix = ERRORS.get(code, ("", "", ""))
    return {
        "code": code,
        "category": int(code.split("-", 1)[0]) if is_valid(code) else None,
        "title": title,
        "inspection": inspection,
        "fix": fix,
        "link": doc_link(code) if is_valid(code) else DOCS_BASE,
    }
