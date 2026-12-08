#!/bin/bash
# Removes SpotiBuild. Your drives and their music are never touched.
set -u
say() { printf '\033[1;34m%s\033[0m\n' "$*"; }
say "Uninstalling SpotiBuild…"
osascript -e 'tell application "SpotiBuild" to quit' >/dev/null 2>&1 || true
sleep 1
for dir in /Applications "$HOME/Applications"; do
  [ -d "$dir/SpotiBuild.app" ] && rm -rf "$dir/SpotiBuild.app" && echo "Removed $dir/SpotiBuild.app"
done
SETTINGS="${XDG_CONFIG_HOME:-$HOME/.config}/SpotiBuild"
if [ -d "$SETTINGS" ]; then
  read -r -p "Also delete your SpotiBuild settings (Spotify keys, cover cache)? [y/N] " answer
  case "$answer" in [yY]*) rm -rf "$SETTINGS"; echo "Settings removed." ;; esac
fi
rm -f "$HOME/Library/Application Support/Uninstall SpotiBuild.command" 2>/dev/null || true
say "SpotiBuild was removed. Your drives and their music are untouched."
read -r -p "Press Enter to close." _
