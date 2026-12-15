#!/usr/bin/env bash
# install.sh — Bootstrap installer for Novium Universal Package Manager (NUPM).
#
#   curl -fsSL https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/install.sh | bash
#
# Downloads the latest NUPM release from GitHub (falls back to a shallow git clone),
# installs it under ~/.novium/nupm, drops nupm/novium/novium-upm shims on ~/.local/bin,
# and persists that bin directory on PATH through the user's shell profile.
set -euo pipefail

REPO="${NOVIUM_REPO:-Invarisum/Novium-Universal-Package-Manager}"
REPO_URL="${NOVIUM_REPO_URL:-https://github.com/${REPO}.git}"

# Per-user by default; --global (or NOVIUM_SCOPE=global) installs system-wide
# and needs sudo. Both scopes are registered on PATH and in shell profiles.
SCOPE="${NOVIUM_SCOPE:-user}"
ASSUME_YES=0
DO_SETUP=1
FORCE=0
UNINSTALL=0
case "${NOVIUM_FORCE:-0}" in 1|true|yes|on) FORCE=1 ;; esac
for arg in "$@"; do
    case "$arg" in
        --global) SCOPE="global" ;;
        --yes|-y) ASSUME_YES=1 ;;
        --no-setup) DO_SETUP=0 ;;
        --force|--reinstall) FORCE=1 ;;
        --uninstall) UNINSTALL=1 ;;
    esac
done
if [ "$SCOPE" = "global" ]; then
    INSTALL_DIR="${NOVIUM_INSTALL_DIR:-/usr/local/lib/novium}"
    BIN_DIR="${NOVIUM_BIN_DIR:-/usr/local/bin}"
else
    INSTALL_DIR="${NOVIUM_INSTALL_DIR:-$HOME/.novium/nupm}"
    BIN_DIR="${NOVIUM_BIN_DIR:-$HOME/.local/bin}"
fi

# Resolve overrides to absolute paths so the shims and profile snippet are unambiguous.
mkdir -p "${BIN_DIR}"
BIN_DIR="$(cd "${BIN_DIR}" && pwd -P)"
mkdir -p "$(dirname "${INSTALL_DIR}")"
INSTALL_DIR="$(cd "$(dirname "${INSTALL_DIR}")" && pwd -P)/$(basename "${INSTALL_DIR}")"

have() { command -v "$1" >/dev/null 2>&1; }

# --- HTTP helpers: curl, then wget, then the already-required Python -------
# Minimal containers (some distro images, fresh macOS) may ship neither curl
# nor wget; Python 3.10+ is guaranteed by the check below, so fall back to it
# instead of giving up and demanding git.
fetch_text() {
    local url="$1"
    if have curl; then
        curl -fsSL "${url}" 2>/dev/null || true
    elif have wget; then
        wget -qO- "${url}" 2>/dev/null || true
    else
        "${PY}" -c 'import sys, urllib.request; sys.stdout.write(urllib.request.urlopen(sys.argv[1], timeout=30).read().decode("utf-8", "replace"))' "${url}" 2>/dev/null || true
    fi
}

fetch_file() {
    local url="$1" out="$2"
    if have curl; then
        curl -fsSL "${url}" -o "${out}"
    elif have wget; then
        wget -qO "${out}" "${url}"
    else
        "${PY}" -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' "${url}" "${out}"
    fi
}

# Always clean up the download directory, even when the script aborts mid-fetch.
TMP_DIR=""
cleanup() {
    if [ -n "${TMP_DIR}" ] && [ -d "${TMP_DIR}" ]; then
        rm -rf "${TMP_DIR}"
    fi
}
trap cleanup EXIT

echo "nupm: checking for Python 3.10+..."
PY=""
for candidate in python3 python; do
    if have "${candidate}" \
       && "${candidate}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
        PY="${candidate}"
        break
    fi
done
if [ -z "${PY}" ] && [ "${UNINSTALL}" -ne 1 ]; then
    echo "nupm: error: Python 3.10+ not found on PATH (tried python3, python)." >&2
    echo "nupm: install it with your package manager, e.g. 'apt install python3' or 'brew install python'," >&2
    echo "nupm: then re-run this installer, followed by 'nupm setup' to scan and repair the toolchain." >&2
    exit 127
fi
PY_PATH=""
if [ -n "${PY}" ]; then
    PY_PATH="$(command -v "${PY}")"
fi

# --- Try to fetch the latest release tarball from GitHub releases -----------
fetch_release() {
    local tag url tmp archive src ok=1

    # NOVIUM_RELEASE_TAG pins an exact release (e.g. a beta prerelease,
    # which the GitHub "latest" endpoint never returns). Without a pin,
    # take the newest release overall (the list is newest-first): during
    # an all-prerelease train /latest still points at the last stable,
    # which would silently install an old version.
    tag="${NOVIUM_RELEASE_TAG:-}"
    if [ -z "${tag}" ]; then
        tag=$(fetch_text "https://api.github.com/repos/${REPO}/releases?per_page=1" \
              | grep -o '"tag_name": *"[^"]*"' | head -1 | cut -d'"' -f4) || true
    fi
    if [ -z "${tag:-}" ]; then
        # Fall back to GitHub's latest-stable endpoint.
        tag=$(fetch_text "https://api.github.com/repos/${REPO}/releases/latest" \
              | grep -o '"tag_name": *"[^"]*"' | head -1 | cut -d'"' -f4) || true
    fi
    [ -n "${tag:-}" ] || {
        echo "nupm: no release tag found; falling back to git clone." >&2
        return 1
    }

    # Prefer the lean source bundle (a few MB) over the full archive
    # tarball; fall through to the tarball below if it is unavailable.
    local lean_url="https://github.com/${REPO}/releases/download/${tag}/nupm-source.zip"
    echo "nupm: downloading release ${tag} (lean bundle)..."
    tmp=$(mktemp -d)
    TMP_DIR="${tmp}"
    archive="${tmp}/nupm-source.zip"
    src="${tmp}/src"
    mkdir -p "${src}"
    ok=1
    fetch_file "${lean_url}" "${archive}" || ok=0
    if [ "${ok}" -eq 1 ]; then
        "${PY}" - "${archive}" "${src}" <<'PYEOF' || ok=0
import sys, zipfile
archive, dest = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(archive) as zf:
    for name in zf.namelist():
        parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
        if not parts or ".." in parts or name.startswith("/"):
            raise SystemExit("unsafe archive member: " + name)
    try:
        zf.extractall(dest, filter="data")
    except TypeError:  # Python without the data filter (pre-3.12 unpatched)
        zf.extractall(dest)
PYEOF
    fi
    if [ "${ok}" -eq 1 ]; then
        for entry in novium-upm.py novium.py; do
            [ -f "${src}/${entry}" ] || ok=0
        done
    fi
    if [ "${ok}" -eq 1 ]; then
        rm -rf "${INSTALL_DIR}"
        mv "${src}" "${INSTALL_DIR}" || ok=0
    fi
    rm -rf "${tmp}"
    TMP_DIR=""
    if [ "${ok}" -eq 1 ]; then
        echo "nupm: installed release ${tag} -> ${INSTALL_DIR}"
        return 0
    fi
    echo "nupm: lean bundle unavailable; falling back to the full release archive." >&2

    url="https://github.com/${REPO}/archive/refs/tags/${tag}.tar.gz"
    echo "nupm: downloading release ${tag}..."
    tmp=$(mktemp -d)
    TMP_DIR="${tmp}"
    archive="${tmp}/nupm.tar.gz"
    src="${tmp}/src"
    mkdir -p "${src}"

    fetch_file "${url}" "${archive}" || ok=0

    # Reject archives containing absolute paths or '..' traversal before extracting.
    if [ "${ok}" -eq 1 ] \
       && tar -tzf "${archive}" 2>/dev/null | grep -Eq '(^/|(^|/)\.\.(/|$))'; then
        echo "nupm: unsafe paths in release archive; falling back to git clone." >&2
        ok=0
    elif [ "${ok}" -eq 1 ]; then
        tar -xzf "${archive}" -C "${src}" --strip-components=1 || ok=0
    fi

    # v1.1 ships two entry points; both must be present for the shims to work.
    for entry in novium-upm.py novium.py; do
        if [ "${ok}" -eq 1 ] && [ ! -f "${src}/${entry}" ]; then
            echo "nupm: release archive is missing ${entry}; falling back to git clone." >&2
            ok=0
        fi
    done

    if [ "${ok}" -eq 1 ]; then
        rm -rf "${INSTALL_DIR}"
        mv "${src}" "${INSTALL_DIR}" || ok=0
    fi
    rm -rf "${tmp}"
    TMP_DIR=""
    [ "${ok}" -eq 1 ] || return 1

    echo "nupm: installed release ${tag} -> ${INSTALL_DIR}"
    return 0
}

# --- Fall back to a shallow git clone ---------------------------------------
fetch_git() {
    if ! have git; then
        echo "nupm: error: git not found; cannot install without git or a GitHub release." >&2
        return 1
    fi
    echo "nupm: cloning ${REPO_URL} -> ${INSTALL_DIR}"
    rm -rf "${INSTALL_DIR}"
    if ! git clone --depth 1 "${REPO_URL}" "${INSTALL_DIR}"; then
        echo "nupm: error: git clone failed." >&2
        return 1
    fi
    for entry in novium-upm.py novium.py; do
        if [ ! -f "${INSTALL_DIR}/${entry}" ]; then
            echo "nupm: error: cloned repository is missing ${entry}." >&2
            return 1
        fi
    done
    echo "nupm: cloned -> ${INSTALL_DIR}"
    return 0
}

# --- Create the PATH shims --------------------------------------------------
write_shim() {
    local name="$1" entry="$2" path="${BIN_DIR}/$1"
    cat > "${path}" <<EOF
#!/usr/bin/env bash
exec "${PY_PATH}" "${INSTALL_DIR}/${entry}" "\$@"
EOF
    chmod +x "${path}"
}

create_shim() {
    mkdir -p "${BIN_DIR}"
    write_shim "nupm" "novium-upm.py"
    write_shim "novium" "novium.py"
    write_shim "novium-upm" "novium-upm.py"
    echo "nupm: shims created in ${BIN_DIR} (nupm, novium, novium-upm)"
}

# --- Persist the bin directory on PATH (idempotent) -------------------------
persist_path() {
    # Make the directory visible to any commands later in this script.
    case ":${PATH}:" in
        *":${BIN_DIR}:"*) ;;
        *) export PATH="${BIN_DIR}:${PATH}" ;;
    esac

    # Choose the profile for the user's shell, with fallbacks to common dotfiles.
    local profile=""
    case "${SHELL:-}" in
        */zsh)  profile="${HOME}/.zshrc" ;;
        */fish) profile="${HOME}/.config/fish/config.fish" ;;
        */bash) profile="${HOME}/.bashrc" ;;
        *)      profile="${HOME}/.profile" ;;
    esac
    if [ ! -e "${profile}" ]; then
        for candidate in "${HOME}/.profile" "${HOME}/.bash_profile" "${HOME}/.zprofile"; do
            if [ -f "${candidate}" ]; then profile="${candidate}"; break; fi
        done
    fi

    mkdir -p "$(dirname "${profile}")"
    touch "${profile}"

    # Single-quote the path so spaces and '$' are stored literally in the profile.
    local quoted="${BIN_DIR//\'/\'\\\'\'}"
    quoted="'${quoted}'"
    local line
    case "${profile}" in
        */config.fish)
            line="fish_add_path ${quoted}"
            ;;
        *)
            line="export PATH=${quoted}:\"\$PATH\""
            ;;
    esac

    # Match the exact line, not just a substring: a similarly named directory
    # (e.g. .../bin2) must not suppress adding this one. The unquoted legacy
    # line is also recognized so older installs are not duplicated.
    if grep -Fxq -- "${line}" "${profile}" 2>/dev/null \
       || grep -Fxq -- "export PATH=${BIN_DIR}:\"\$PATH\"" "${profile}" 2>/dev/null; then
        echo "nupm: ${BIN_DIR} already in ${profile}; leaving it unchanged."
        return 0
    fi

    printf '\n# Added by the NUPM installer\n%s\n' "${line}" >> "${profile}"
    echo "nupm: added ${BIN_DIR} to PATH in ${profile}."
}

# --- One approved step finishes the whole machine setup ---------------------
finish_setup() {
    [ "${DO_SETUP}" -eq 1 ] || return 0
    local launcher="${BIN_DIR}/nupm"
    [ -x "${launcher}" ] || return 0
    local answer=""
    if [ "${ASSUME_YES}" -eq 1 ]; then
        answer="y"
    elif [ -t 0 ]; then
        printf 'nupm: scan this PC and install missing tools now? [Y/n] '
        read -r answer || answer=""
    else
        echo "nupm: run 'nupm setup' to scan and install missing tools."
        return 0
    fi
    case "${answer}" in
        ""|[yY]|[yY][eE][sS])
            echo "nupm: scanning and installing missing tools..."
            "${launcher}" setup --yes --no-register
            echo "nupm: setup complete. Run 'nupm doctor' any time."
            ;;
        *)
            echo "nupm: skipped dependency setup. Run 'nupm setup' whenever you're ready."
            ;;
    esac
}

# --- Self-uninstall -----------------------------------------------------------
uninstall_nupm() {
    echo "nupm: uninstalling NUPM..."
    if [ -x "${BIN_DIR}/nupm" ]; then
        "${BIN_DIR}/nupm" daemon stop >/dev/null 2>&1 || true
    fi
    rm -rf "${INSTALL_DIR}"
    echo "nupm: removed ${INSTALL_DIR}"
    rm -f "${BIN_DIR}/nupm" "${BIN_DIR}/novium" "${BIN_DIR}/novium-upm" "${BIN_DIR}/nupm-fast"
    echo "nupm: removed launchers from ${BIN_DIR}"
    # Strip our PATH lines from every profile the installer may have touched.
    local quoted="'${BIN_DIR//\'/\'\\\'\'}'"
    for profile in "${HOME}/.bashrc" "${HOME}/.zshrc" "${HOME}/.profile" \
                   "${HOME}/.bash_profile" "${HOME}/.zprofile" \
                   "${HOME}/.config/fish/config.fish"; do
        [ -f "${profile}" ] || continue
        local tmpf
        tmpf=$(mktemp)
        grep -Fvx -- "export PATH=${quoted}:\"\$PATH\"" "${profile}" 2>/dev/null \
          | grep -Fvx -- "export PATH=${BIN_DIR}:\"\$PATH\"" 2>/dev/null \
          | grep -Fvx -- "fish_add_path ${quoted}" 2>/dev/null > "${tmpf}" || true
        # Drop the '# Added by the NUPM installer' comment lines too.
        grep -Fvx -- "# Added by the NUPM installer" "${tmpf}" > "${profile}" || true
        rm -f "${tmpf}"
        # Strip the managed shell-init snippet block, if present.
        tmpf=$(mktemp)
        awk 'BEGIN{s=0} /# >>> nupm shell init >>>/{s=1; next} /# <<< nupm shell init <<</{s=0; next} !s{print}' "${profile}" > "${tmpf}" && mv "${tmpf}" "${profile}" || rm -f "${tmpf}"
    done
    echo "nupm: NUPM removed. Close and reopen your terminal — already-open shells still have the old PATH."
}

# --- Main -------------------------------------------------------------------
main() {
    if [ "${UNINSTALL}" -eq 1 ]; then
        uninstall_nupm
        exit 0
    fi
    if [ "${FORCE}" -eq 1 ]; then
        echo "nupm: force: removing previous installations"
        rm -rf "${INSTALL_DIR}" "${BIN_DIR}"
    fi
    if ! fetch_release && ! fetch_git; then
        echo "nupm: error: could not download or clone NUPM." >&2
        exit 1
    fi
    create_shim
    persist_path

    # Register the managed shell snippets (functions beat PATH executables in
    # zsh/bash too). Failures are non-fatal: the shims still work on PATH.
    for sh in bash zsh; do
        "${BIN_DIR}/nupm" shell init "$sh" --install >/dev/null 2>&1 || true
    done

    # Verify the installed shims actually run before declaring success.
    local launcher version_out
    for launcher in nupm novium; do
        if ! version_out=$("${BIN_DIR}/${launcher}" --version 2>/dev/null); then
            echo "nupm: error: ${launcher} launcher failed its smoke test." >&2
            exit 1
        fi
        if [ "${launcher}" = "nupm" ]; then VERIFIED_VERSION="${version_out}"; fi
    done

    finish_setup

    echo
    echo "nupm: installed successfully${VERIFIED_VERSION:+ (${VERIFIED_VERSION})}."

    # Auto-verify: first-run check, non-fatal if the project dir has quirks.
    if "${BIN_DIR}/nupm" quickstart >/dev/null 2>&1; then
        echo "nupm: quickstart check passed."
    fi

    echo "  Launchers: ${BIN_DIR}/nupm, ${BIN_DIR}/novium, ${BIN_DIR}/novium-upm"
    echo "  Close and reopen your terminal (already-open shells won't see the new PATH), then run:"
    echo "    nupm --version"
    echo "    nupm doctor"
    echo "    novium --version"
    echo
}

main "$@"
