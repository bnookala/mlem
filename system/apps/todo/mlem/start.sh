#!/bin/bash
# Starts mlem in the menu bar as its own Mac app (mlem.app, made here the first time), restarting it if it is already
# running. Works from any terminal app. What mlem does is written to ~/Library/Application Support/mlem/mlem.log.
set -euo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
STATE="$HOME/Library/Application Support/mlem"
"$HERE/.venv/bin/python" "$HERE/mlem.py" make-app
pkill -f "$HERE/mlem.app/Contents/MacOS/" || true
pkill -f "$HERE/mlem.py run" || true
for _ in 1 2 3 4 5 6 7 8 9 10; do
  if ! pgrep -f "$HERE/mlem.app/Contents/MacOS/" > /dev/null && ! pgrep -f "$HERE/mlem.py run" > /dev/null; then
    break
  fi
  sleep 0.5
done
open "$HERE/mlem.app"
for _ in 1 2 3 4 5 6 7 8 9 10; do
  if pgrep -f "$HERE/mlem.py run" > /dev/null; then
    HOTKEY="$("$HERE/.venv/bin/python" -c 'import json, mlem; print(mlem.describe_hotkey(json.load(open("settings.json")).get("hotkey", "control+option+v")))')"
    echo "mlem is running as its own app. Look for the microphone in your menu bar, press $HOTKEY, and say what you need to do."
    echo "The first time, your Mac asks to let mlem use the microphone: click Allow."
    exit 0
  fi
  sleep 0.5
done
echo "mlem did not start. What it said is at the end of $STATE/mlem.log"
exit 1
