#!/bin/bash
# What mlem.app runs (see mlem.py): start when the app opens, running every few seconds while it is open (the app
# quits once mlem has), and stop when the app is quit. Everything started from here is mlem.app's to macOS, so the
# microphone is asked for, and allowed, for mlem itself. Changing this file leaves the app, and that permission, alone.
set -euo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
STATE="$HOME/Library/Application Support/mlem"
case "${1:-}" in
  start)
    mkdir -p "$STATE"
    if pkill -f "$HERE/mlem.py run"; then
      sleep 1
    fi
    MLEM_IN_APP=1 PYTHONIOENCODING=utf-8 nohup "$HERE/.venv/bin/python" "$HERE/mlem.py" run >> "$STATE/mlem.log" 2>&1 < /dev/null &
    ;;
  running)
    pgrep -f "$HERE/mlem.py run" > /dev/null
    ;;
  stop)
    pkill -f "$HERE/mlem.py run" || true
    ;;
  *)
    echo "usage: app.sh start|running|stop" >&2
    exit 2
    ;;
esac
