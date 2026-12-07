#!/bin/sh
# Installs MusicDriveSync for the current user and adds it to the app menu.
# Run from the unzipped Linux folder:   ./install.sh
# Remove again with:                    ./install.sh --uninstall
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="$HOME/.local/bin"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/512x512/apps"

if [ "$1" = "--uninstall" ]; then
  rm -f "$BIN/MusicDriveSync" "$APPS/musicdrivesync.desktop" "$ICONS/musicdrivesync.png"
  echo "MusicDriveSync removed (your drives and their music are untouched)."
  exit 0
fi

mkdir -p "$BIN" "$APPS" "$ICONS"
install -m 755 "$DIR/MusicDriveSync" "$BIN/MusicDriveSync"
install -m 644 "$DIR/musicdrivesync.png" "$ICONS/musicdrivesync.png"
cat > "$APPS/musicdrivesync.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=MusicDriveSync
Comment=Keep Spotify playlists in sync on USB drives, SD cards and MP3 players
Exec=$BIN/MusicDriveSync
Icon=musicdrivesync
Terminal=false
Categories=AudioVideo;Audio;Utility;
StartupWMClass=MusicDriveSync
EOF
update-desktop-database "$APPS" >/dev/null 2>&1 || true
gtk-update-icon-cache -q "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true
echo "Installed. Open MusicDriveSync from your app menu, or run: $BIN/MusicDriveSync"
