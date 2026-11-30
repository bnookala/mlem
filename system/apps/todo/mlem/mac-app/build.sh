#!/bin/bash
# Makes mlem's Mac app from the Swift files beside this script and puts it in your Applications folder
# (~/Applications/mlem.app). mlem's voice helper runs this by itself whenever these files change; to run it yourself:
#   bash ~/mlem/mac-app/build.sh
# With --print-hash it only prints which copy of the source this is (the helper compares it with the app's).
set -euo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
HELPER_FOLDER="$(cd .. && pwd)"
export LC_ALL=C
HASH="$(cat Sources/*.swift Info.plist build.sh ../icons/mlem.icns | shasum -a 256 | cut -c1-16)"
if [ "${1:-}" = "--print-hash" ]; then
  echo "$HASH"
  exit 0
fi

TOOLS="$(xcode-select -p 2>/dev/null || true)"
if [ -z "$TOOLS" ] || { [ ! -x "$TOOLS/usr/bin/swiftc" ] && [ ! -x "$TOOLS/Toolchains/XcodeDefault.xctoolchain/usr/bin/swiftc" ]; }; then
  echo "NO_DEVELOPER_TOOLS: making mlem's Mac app needs Apple's command line developer tools. Install them by running: xcode-select --install"
  exit 3
fi

BUILD="$HERE/build"
APP="$BUILD/mlem.app"
DEST="$HOME/Applications/mlem.app"
rm -rf "$BUILD"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
echo "Compiling mlem's Mac app ($HASH)..."
xcrun swiftc -O -parse-as-library -target arm64-apple-macos14.0 -module-name mlem \
  -o "$APP/Contents/MacOS/mlem" Sources/*.swift
sed -e "s|@SOURCE_HASH@|$HASH|" -e "s|@HELPER_FOLDER@|$HELPER_FOLDER|" Info.plist > "$APP/Contents/Info.plist"
cp ../icons/mlem.icns "$APP/Contents/Resources/mlem.icns"
codesign --force --sign - "$APP"

# The app in place is replaced whole (never written over), so a copy of it that is running carries on until it restarts.
mkdir -p "$HOME/Applications"
rm -rf "$DEST.new"
ditto "$APP" "$DEST.new"
rm -rf "$DEST"
mv "$DEST.new" "$DEST"
LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister
"$LSREGISTER" -f "$DEST" || true
echo "BUILT $HASH $DEST"
