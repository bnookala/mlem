#!/bin/bash
# Stops mlem for certain and starts it again: asks it to stop, ends it outright if it is still running five seconds
# later (a stuck mlem that start.sh alone would leave running), then starts it with start.sh. Works from any terminal app:
#   bash ~/mlem/restart.sh
set -euo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
STATE="$HOME/Library/Application Support/mlem"
# How long mlem has to stop by itself before it is ended outright, in seconds.
GRACE="${MLEM_STOP_GRACE:-5}"
# mlem itself, and the small app that runs it.
PATTERNS=("$HERE/mlem.py run" "$HERE/mlem.app/Contents/MacOS/")

running() {
  for pattern in "${PATTERNS[@]}"; do
    if pgrep -f "$pattern" > /dev/null; then
      return 0
    fi
  done
  return 1
}

stop_all() {
  for pattern in "${PATTERNS[@]}"; do
    pkill "$@" -f "$pattern" || true
  done
}

if running; then
  echo "Stopping mlem..."
  stop_all
  waited=0
  while running && [ "$waited" -lt $((GRACE * 2)) ]; do
    sleep 0.5
    waited=$((waited + 1))
  done
  if running; then
    echo "mlem did not stop by itself, so it is being ended."
    stop_all -9
    sleep 1
  fi
  if running; then
    echo "mlem could not be stopped. What it last said is at the end of $STATE/mlem.log"
    exit 1
  fi
else
  echo "mlem was not running."
fi

echo "Starting mlem..."
exec bash "$HERE/start.sh"
