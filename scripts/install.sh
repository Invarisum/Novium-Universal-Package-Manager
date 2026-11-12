#!/usr/bin/env bash
# install.sh — Bootstrap installer for Novium Universal Package Manager (NUPM).
# Clones/copies the repo and puts nupm on PATH.
set -euo pipefail

REPO_URL="${NOVIUM_REPO_URL:-https://github.com/novium/nupm.git}"
INSTALL_DIR="${NOVIUM_INSTALL_DIR:-$HOME/.novium/nupm}"
BIN_DIR="${NOVIUM_BIN_DIR:-$HOME/.local/bin}"

mkdir -p "$BIN_DIR"

if [ -d "$INSTALL_DIR" ]; then
    echo "nupm: already installed at $INSTALL_DIR. Pulling updates..."
    git -C "$INSTALL_DIR" pull --ff-only || true
else
    echo "nupm: cloning $REPO_URL -> $INSTALL_DIR"
    git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
fi

# Create a PATH shim that execs novium-upm.py from the install dir.
cat > "$BIN_DIR/nupm" <<EOF
#!/usr/bin/env bash
exec python3 "$INSTALL_DIR/novium-upm.py" "\$@"
EOF
chmod +x "$BIN_DIR/nupm"

echo "nupm: installed. Add $BIN_DIR to your PATH, then run: nupm --version"
