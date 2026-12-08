#!/usr/bin/env bash
# Removes SpotiBuild from this Linux computer / Chromebook (Linux).
# Your drives and their music are never touched.
#   ./uninstall.sh            remove the app, ask about settings
#   ./uninstall.sh --purge    also remove settings and the cover cache
#   ./uninstall.sh --yes      don't ask (keeps settings unless --purge)
set -u
BIN="$HOME/.local/bin"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/512x512/apps"
SHARE="${XDG_DATA_HOME:-$HOME/.local/share}/SpotiBuild"
SETTINGS="${XDG_CONFIG_HOME:-$HOME/.config}/SpotiBuild"
PURGE=0; ASK=1
for arg in "$@"; do
  case "$arg" in --purge) PURGE=1 ;; --yes|-y) ASK=0 ;; esac
done
say() { printf '\033[1;34m%s\033[0m\n' "$*"; }

say "Uninstalling SpotiBuild…"
pkill -x SpotiBuild 2>/dev/null || true
rm -f "$BIN/SpotiBuild" "$APPS/spotibuild.desktop" "$ICONS/spotibuild.png"
# the app's name before 1.6.1
rm -f "$BIN/MusicDriveSync" "$APPS/musicdrivesync.desktop" "$ICONS/musicdrivesync.png"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" 2>/dev/null || true

if [ -d "$SETTINGS" ] && [ "$PURGE" = 0 ] && [ "$ASK" = 1 ] && [ -t 0 ]; then
  read -r -p "Also delete your SpotiBuild settings (Spotify keys, cover cache)? [y/N] " answer
  case "$answer" in [yY]*) PURGE=1 ;; esac
fi
if [ "$PURGE" = 1 ]; then
  rm -rf "$SETTINGS" "${XDG_CONFIG_HOME:-$HOME/.config}/MusicDriveSync"
  echo "Settings removed."
fi
rm -rf "$SHARE"
say "SpotiBuild was removed. Your drives and their music are untouched."
echo "(spotDL, FFmpeg and Deno were left installed; remove them with: pipx uninstall spotdl)"
