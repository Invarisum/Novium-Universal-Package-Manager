#!/usr/bin/env bash
# install.sh — Bootstrap installer for Novium Universal Package Manager (NUPM).
#
#   curl -fsSL https://github.com/novium/nupm/releases/latest/download/install.sh | bash
#
# Downloads the latest NUPM release from GitHub (falls back to a shallow git clone),
# installs it under ~/.novium/nupm, and drops a `nupm` shim on ~/.local/bin.
set -euo pipefail

REPO="${NOVIUM_REPO:-novium/nupm}"
REPO_URL="${NOVIUM_REPO_URL:-https://github.com/${REPO}.git}"
INSTALL_DIR="${NOVIUM_INSTALL_DIR:-$HOME/.novium/nupm}"
BIN_DIR="${NOVIUM_BIN_DIR:-$HOME/.local/bin}"

have() { command -v "$1" >/dev/null 2>&1; }

echo "nupm: checking for Python 3.10+..."
if have python3; then PY=python3; elif have python; then PY=python; else
    echo "nupm: error: no python3/python on PATH. Install Python 3.10+ first." >&2
    exit 127
fi
"$PY" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" || {
    echo "nupm: error: Python 3.10+ required." >&2
    exit 127
}

# --- Try to fetch the latest release tarball from GitHub releases -----------
fetch_release() {
    local tag url tmp archive
    if ! have curl && ! have wget; then
        echo "nupm: neither curl nor wget found; falling back to git clone." >&2
        return 1
    fi

    if have curl; then
        tag=$(curl -fsS "https://api.github.com/repos/${REPO}/releases/latest" 2>/dev/null \
              | grep -o '"tag_name": *"[^"]*"' | head -1 | cut -d'"' -f4) || true
    else
        tag=$(wget -qO- "https://api.github.com/repos/${REPO}/releases/latest" 2>/dev/null \
              | grep -o '"tag_name": *"[^"]*"' | head -1 | cut -d'"' -f4) || true
    fi
    [ -z "${tag:-}" ] && return 1

    url="https://github.com/${REPO}/archive/refs/tags/${tag}.tar.gz"
    echo "nupm: downloading release ${tag}..."
    tmp=$(mktemp -d)
    archive="${tmp}/nupm.tar.gz"
    if have curl; then
        curl -fsSL "${url}" -o "${archive}" || return 1
    else
        wget -qO "${archive}" "${url}" || return 1
    fi

    mkdir -p "$(dirname "${INSTALL_DIR}")"
    rm -rf "${INSTALL_DIR}" "${tmp}/src"
    mkdir -p "${tmp}/src"
    tar -xzf "${archive}" -C "${tmp}/src" --strip-components=1 || return 1
    mv "${tmp}/src" "${INSTALL_DIR}"
    rm -rf "${tmp}"
    echo "nupm: installed release ${tag} -> ${INSTALL_DIR}"
    return 0
}

# --- Fall back to a shallow git clone ---------------------------------------
fetch_git() {
    if ! have git; then
        echo "nupm: error: git not found; cannot install without git or a release download." >&2
        return 1
    fi
    echo "nupm: cloning ${REPO_URL} -> ${INSTALL_DIR}"
    mkdir -p "$(dirname "${INSTALL_DIR}")"
    rm -rf "${INSTALL_DIR}"
    git clone --depth 1 "${REPO_URL}" "${INSTALL_DIR}" || return 1
    echo "nupm: cloned -> ${INSTALL_DIR}"
    return 0
}

# --- Create the PATH shim ---------------------------------------------------
create_shim() {
    mkdir -p "${BIN_DIR}"
    cat > "${BIN_DIR}/nupm" <<EOF
#!/usr/bin/env bash
exec python3 "${INSTALL_DIR}/novium-upm.py" "\$@"
EOF
    chmod +x "${BIN_DIR}/nupm"
    echo "nupm: shim created at ${BIN_DIR}/nupm"
}

# --- Main -------------------------------------------------------------------
main() {
    if ! fetch_release && ! fetch_git; then
        echo "nupm: error: could not download or clone NUPM." >&2
        exit 1
    fi
    create_shim

    echo
    echo "nupm: installed successfully."
    echo "  Add ${BIN_DIR} to your PATH, then run:"
    echo "    nupm --version"
    echo "    nupm init my-app --kind lang"
    echo
    case ":${PATH}:" in
        *":${BIN_DIR}:"*) ;;
        *) echo "nupm: note: ${BIN_DIR} is not on your PATH — add it to your shell profile." ;;
    esac
}

main "$@"
