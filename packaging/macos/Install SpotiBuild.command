#!/bin/bash
# Installs SpotiBuild.app into Applications and clears the "downloaded from the
# internet" block so it opens normally. Double-click this file to run it.
set -u
cd "$(dirname "$0")"
APP="SpotiBuild.app"
say() { printf '\033[1;34m%s\033[0m\n' "$*"; }
if [ ! -d "$APP" ]; then
  echo "SpotiBuild.app wasn't found next to this script."; read -r -p "Press Enter to close." _; exit 1
fi
TARGET="/Applications"
if [ ! -w "$TARGET" ]; then
  TARGET="$HOME/Applications"; mkdir -p "$TARGET"
fi
say "Installing SpotiBuild into $TARGET…"
osascript -e 'tell application "SpotiBuild" to quit' >/dev/null 2>&1 || true
rm -rf "$TARGET/$APP"
ditto "$APP" "$TARGET/$APP"
xattr -dr com.apple.quarantine "$TARGET/$APP" 2>/dev/null || true
# the app's name before 1.6.1
rm -rf "$TARGET/MusicDriveSync.app" "$HOME/Applications/MusicDriveSync.app" 2>/dev/null || true
cp "Uninstall SpotiBuild.command" "$HOME/Library/Application Support/" 2>/dev/null || true
say "Done! SpotiBuild is in $TARGET (and Launchpad)."
echo "To remove it later, double-click \"Uninstall SpotiBuild.command\"."
read -r -p "Open SpotiBuild now? [Y/n] " answer
case "$answer" in [nN]*) ;; *) open "$TARGET/$APP" ;; esac
