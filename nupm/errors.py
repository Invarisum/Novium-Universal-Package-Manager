"""Structured error codes for the NUPM CLI.

Every failure surfaces a code of the form ``X-XX``:

* the first digit (``X``) is the category — ``1`` nupm core, ``2`` install,
  ``3`` network, ``4`` build/test, ``5`` everything else;
* ``-`` is the fixed separator (the ``z`` in the ``XzXX`` pattern);
* the trailing two digits (``XX``) identify the specific failure.

When an error carries a code the CLI prints the code, a one-line inspection
of what is wrong, and a link to this repository's ``docs/error_codes.md``
entry for the code, so both humans and agents can act on it.
"""
from __future__ import annotations

import re
from typing import Any

#: Base URL of the human-readable error catalog in this repository.
DOCS_BASE = (
    "https://github.com/Invarisum/Novium-Universal-Package-Manager"
    "/blob/main/docs/error_codes.md"
)

#: Category digit -> human label.
CATEGORIES: dict[int, str] = {
    1: "nupm core (manifest, lockfile, config, cache, CLI)",
    2: "install (resolve, fetch, verify, handlers, winget)",
    3: "network (DNS, TLS, HTTP, registry endpoints)",
    4: "build/test (tasks, toolchains, compile, suites)",
    5: "other (permissions, input, platform, limits)",
}

_CODE_RE = re.compile(r"^([1-5])-\d{2}$")

# code -> (title, inspection line). Titles render in the CLI block; the
# docs catalog carries the same codes as ``## X-XX`` headings.
ERRORS: dict[str, tuple[str, str]] = {
    # -- 1: nupm core -----------------------------------------------------
    "1-01": ("manifest not found", "no novium.json in this directory; run `nupm init` first"),
    "1-02": ("manifest validation failed", "novium.json does not satisfy the manifest schema"),
    "1-03": ("lockfile missing", "no novium.lock.json; run `nupm install` to create one"),
    "1-04": ("lockfile integrity failed", "content hash or package checksums no longer match the lockfile"),
    "1-05": ("lockfile drift", "novium.lock.json is out of date with novium.json"),
    "1-06": ("config invalid", "a nupm.conf file (or NOVIUM_CONFIG) failed to parse"),
    "1-07": ("unknown config key", "the configuration key is not part of the NUPM schema"),
    "1-08": ("usage error", "arguments do not match the command's expected usage"),
    "1-09": ("unknown command", "the subcommand does not exist (check `nupm help all`)"),
    "1-10": ("project store corrupt", "the .novium directory has missing/corrupt metadata"),
    "1-11": ("cache metadata corrupt", "the global cache entry lacks a readable .novium-package.json"),
    "1-12": ("unsupported package kind", "the package kind is not one of the 8 manifest domains"),
    "1-13": ("manifest version unsupported", "novium.json uses an edition this NUPM cannot read"),
    "1-14": ("environment broken", "the materialized .novium env is missing activation scripts"),
    "1-15": ("daemon unavailable", "the persistent fast-command server is not running or is stale"),
    "1-16": ("workspace member missing", "a workspace member directory does not exist"),
    "1-17": ("background job failure", "a queued background job ended in an error state"),
    # -- 2: install --------------------------------------------------------
    "2-01": ("resolution failed", "the dependency solver could not satisfy the requirements"),
    "2-02": ("package not found", "no registry entry matches this package name"),
    "2-03": ("version conflict", "requested versions conflict across dependencies"),
    "2-04": ("checksum mismatch", "downloaded artifact hash does not match the recorded SHA-256"),
    "2-05": ("offline cache miss", "--offline was set but the artifact is not in the local cache"),
    "2-06": ("backend delegate failed", "the external package manager (pip/cargo/go/apt) reported an error"),
    "2-07": ("handler failed", "the package-kind handler crashed during install/post-install"),
    "2-08": ("package metadata invalid", "the registry entry is missing required fields (url/sha256/kind)"),
    "2-09": ("registry signature untrusted", "the registry index is unsigned or fails signature verification"),
    "2-10": ("publisher key mismatch", "the index signature does not match the pinned publisher key"),
    "2-11": ("winget install failed", "the winget CLI returned a non-success exit code"),
    "2-12": ("external tool install failed", "installing directly from a vendor URL failed"),
    "2-13": ("download page unreadable", "no downloadable artifacts were found on --from-page"),
    "2-14": ("unsafe artifact path", "the archive contains absolute paths or .. traversal (ZipSlip)"),
    "2-15": ("post-install failed", "a post-install hook (env materialization, shims) failed"),
    "2-16": ("uninstall failed", "the package store/lockfile could not be updated"),
    "2-17": ("runtime toolchain failed", "installing a Novium runtime toolchain failed"),
    "2-18": ("local source missing", "an editable/local-path dependency does not exist on disk"),
    "2-19": ("install interrupted", "a previous install left partial state; re-run to repair"),
    "2-20": ("insufficient space", "not enough free disk space for the download/extract"),
    # -- 3: network ----------------------------------------------------------
    "3-01": ("network unreachable", "DNS resolution or the TCP connection to the host failed"),
    "3-02": ("TLS failure", "the TLS handshake or certificate chain failed verification"),
    "3-03": ("HTTP error", "the remote server answered with an HTTP error status"),
    "3-04": ("timeout", "the remote did not respond within the configured timeout"),
    "3-05": ("registry unreachable", "the configured registry endpoint could not be reached"),
    "3-06": ("registry index malformed", "registry.json is not valid JSON or has an unexpected shape"),
    "3-07": ("signature material missing", "the signed index has no signature block to verify"),
    "3-08": ("proxy misconfigured", "the configured proxy refused or failed the request"),
    "3-09": ("rate limited", "the remote answered 429; retry later"),
    "3-10": ("transfer corrupted", "the byte stream ended early or failed mid-transfer"),
    # -- 4: build/test -------------------------------------------------------
    "4-01": ("build task failed", "the build command exited non-zero"),
    "4-02": ("test task failed", "the test command exited non-zero"),
    "4-03": ("lint task failed", "the lint command exited non-zero"),
    "4-04": ("build tool missing", "the build tool (cmake/cargo/go/...) is not on PATH"),
    "4-05": ("no build task found", "no declared or auto-detected build/run/test task for this project"),
    "4-06": ("build system error", "the build system failed during configure/generate"),
    "4-07": ("compile/link failure", "the compiler or linker reported errors"),
    "4-08": ("test framework missing", "the declared test runner is not installed"),
    "4-09": ("stress framework missing", "Novium Test framework/universal_stress was not found"),
    "4-10": ("artifact missing", "the expected build output was not produced"),
    "4-11": ("toolchain too old", "the toolchain version is below the required minimum"),
    "4-12": ("unknown build target/profile", "the --target/--profile does not match a known build configuration"),
    # -- 5: other ------------------------------------------------------------
    "5-01": ("permission denied", "the filesystem or OS refused the operation (elevation needed)"),
    "5-02": ("file locked", "another process holds a lock on the file"),
    "5-03": ("disk full", "the filesystem reported no space left"),
    "5-04": ("interrupted", "the operation was cancelled by the user (Ctrl-C)"),
    "5-05": ("internal error", "an unexpected NUPM bug; please report it with this code"),
    "5-06": ("platform unsupported", "this feature is not implemented on the current OS"),
    "5-07": ("optional dependency missing", "an optional extra (e.g. 'cryptography') is not installed"),
    "5-08": ("invalid input", "a URL, path or package spec is malformed"),
    "5-09": ("resource limit exceeded", "a size/length/time limit configured for safety was hit"),
    "5-10": ("disabled by policy", "config or trust policy disables this operation"),
}


class CodedError(Exception):
    """An error that carries an ``X-XX`` code for the CLI to surface."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or ERRORS.get(code, (None, ""))[0])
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
    """Deep link to the code's entry in the repository error catalog."""
    return f"{DOCS_BASE}#{anchor(code)}"


def format_error(code: str, detail: str = "") -> str:
    """Render the human/agent block shown whenever a coded error appears."""
    title, inspection = ERRORS.get(
        code, ("unknown error code", "this code is not in the catalog; "
               "see the full list at the link below"))
    lines = [
        f"error {code}: {title}",
        f"  inspection: {inspection}",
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
    title, inspection = ERRORS.get(code, ("", ""))
    return {
        "code": code,
        "category": int(code.split("-", 1)[0]) if is_valid(code) else None,
        "title": title,
        "inspection": inspection,
        "link": doc_link(code) if is_valid(code) else DOCS_BASE,
    }
