#!/bin/sh
# MusicDriveSync installer for Linux and Chromebooks (Linux development environment).
#
#   bash install.sh              install the app (and offer to install spotDL, FFmpeg, Deno)
#   bash install.sh --no-tools   install the app only
#   bash install.sh --uninstall  remove the app (your drives and music are untouched)
#
# Works without root: the app goes to ~/.local/bin and the app menu.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="$HOME/.local/bin"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS="$DATA/applications"
ICONS="$DATA/icons/hicolor/512x512/apps"
CHROMEBOOK=0
{ [ -e /dev/.cros_milestone ] || [ -d /opt/google/cros-containers ]; } && CHROMEBOOK=1

say() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*"; }

if [ "$1" = "--uninstall" ]; then
  rm -f "$BIN/MusicDriveSync" "$APPS/musicdrivesync.desktop" "$ICONS/musicdrivesync.png"
  say "MusicDriveSync removed. Your drives and their music are untouched."
  exit 0
fi

# Pick the right build: a single binary next to this script, or bin/<arch>/.
ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64) ARCH=x86_64 ;;
  aarch64|arm64) ARCH=aarch64 ;;
  *) warn "This computer is $ARCH; MusicDriveSync is built for x86_64 and aarch64 (ARM64) only."; exit 1 ;;
esac
SRC="$DIR/MusicDriveSync"
[ -f "$DIR/bin/$ARCH/MusicDriveSync" ] && SRC="$DIR/bin/$ARCH/MusicDriveSync"
if [ ! -f "$SRC" ]; then
  warn "Couldn't find the MusicDriveSync program for $ARCH next to this script."; exit 1
fi
if command -v file >/dev/null 2>&1; then
  case "$ARCH:$(file -b "$SRC")" in
    x86_64:*aarch64*|aarch64:*x86-64*)
      warn "This download is for a different processor. Get the $ARCH (or Chromebook) zip instead."; exit 1 ;;
  esac
fi

say "Installing MusicDriveSync ($ARCH)…"
mkdir -p "$BIN" "$APPS" "$ICONS"
cp "$SRC" "$BIN/MusicDriveSync" && chmod 755 "$BIN/MusicDriveSync"
cp "$DIR/musicdrivesync.png" "$ICONS/musicdrivesync.png" 2>/dev/null || true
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
gtk-update-icon-cache -q "$DATA/icons/hicolor" >/dev/null 2>&1 || true

if ! "$BIN/MusicDriveSync" --version >/dev/null 2>&1; then
  warn "The app couldn't start here. It needs Debian 11 / Ubuntu 20.04 or newer (glibc 2.31+)."
fi

# Optional: install the helper tools the app uses.
if [ "$1" != "--no-tools" ]; then
  printf 'Install the helper tools now (spotDL, FFmpeg, Deno)? [Y/n] '
  read -r answer || answer=n
  case "$answer" in
    n*|N*) say "Skipped. The app's Setup & tools screen can install them later." ;;
    *)
      SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"
      if command -v apt-get >/dev/null 2>&1; then
        $SUDO apt-get update -q && $SUDO apt-get install -y -q pipx ffmpeg
      elif command -v dnf >/dev/null 2>&1; then
        $SUDO dnf install -y pipx ffmpeg-free || $SUDO dnf install -y pipx ffmpeg
      elif command -v pacman >/dev/null 2>&1; then
        $SUDO pacman -S --needed --noconfirm python-pipx ffmpeg
      elif command -v zypper >/dev/null 2>&1; then
        $SUDO zypper install -y python3-pipx ffmpeg
      else
        warn "Unknown package manager: install pipx and ffmpeg yourself, then run: pipx install spotdl"
      fi
      if command -v pipx >/dev/null 2>&1; then
        pipx install --force spotdl
        "$HOME/.local/bin/spotdl" --download-deno </dev/null || echo n | "$HOME/.local/bin/spotdl" --download-deno || true
      fi
      "$BIN/MusicDriveSync" --check --no-color || true
      ;;
  esac
fi

say "Done! Open MusicDriveSync from your app menu, or run: $BIN/MusicDriveSync"
if [ "$CHROMEBOOK" = 1 ]; then
  echo
  say "Chromebook tip: to sync a USB drive, open the Files app, right-click the drive"
  echo "    and choose \"Share with Linux\". It then shows up in MusicDriveSync."
fi
