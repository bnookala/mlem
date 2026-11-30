#!/bin/bash
# Sets up mlem on this Mac and starts it. Run it with the code from the setup command in mlem in Imbue Studio:
#   bash ~/mlem/install.sh <code>
# Running it again without a code updates mlem's parts and restarts it.
set -euo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
CODE="${1:-}"
STATE="$HOME/Library/Application Support/mlem"

step() { printf '\n\033[1m%s\033[0m\n' "$1"; }

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "mlem needs a Mac with Apple Silicon (M1 or newer)."
  exit 1
fi
if [ "$(sw_vers -productVersion | cut -d. -f1)" -lt 14 ]; then
  echo "mlem needs macOS 14 (Sonoma) or newer; this Mac has $(sw_vers -productVersion)."
  exit 1
fi
if [ ! -f settings.json ]; then
  echo "settings.json is missing from $HERE, so mlem does not know where your list is."
  exit 1
fi

export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  step "Installing uv, which installs mlem's parts..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

step "Installing mlem's parts (Python and the speech engine)..."
uv sync

if [ -n "$CODE" ]; then
  step "Connecting to your to-do list..."
  uv run --no-sync --quiet python mlem.py join "$CODE"
elif [ ! -f "$STATE/connection.json" ]; then
  echo "Run this with the code from mlem in Imbue Studio: click \"Voice from your Mac\" at the top and create a setup command."
  exit 1
fi

step "Getting the speech model (about 1.6 GB, once)..."
uv run --no-sync --quiet python mlem.py download-model

step "Starting mlem as its own Mac app (it also starts by itself when you log in)..."
bash "$HERE/start.sh"
